"""fetch_step retries upstream errors (e.g. ECMWF's bucket answering 503) on a slow, jittered clock."""

import pandas as pd
import pytest

from pipeline import sources


class FlakyHerbie:
    """Stands in for a Herbie object: download fails `failures` times, then writes a file."""
    grib = idx = "present"

    def __init__(self, state, tmp_path):
        self.state, self.tmp_path = state, tmp_path

    def download(self, search, verbose=False, overwrite=True):
        if self.state["failures"]:
            self.state["failures"] -= 1
            raise RuntimeError("503 Server Error: Service Unavailable")
        path = self.tmp_path / "subset.grib2"
        path.write_bytes(b"grib")
        return path


@pytest.fixture
def flaky(monkeypatch, tmp_path):
    state = {"failures": 0}
    monkeypatch.setattr(sources, "herbie", lambda spec, init, fhr, priority=None: FlakyHerbie(state, tmp_path))
    monkeypatch.setattr(sources, "read_messages", lambda path: ["msg"])
    return state


def test_fetch_step_waits_longer_each_time_then_succeeds(flaky):
    flaky["failures"] = 3
    slept = []
    msgs = sources.fetch_step(sources.MODELS["ecmwf"], pd.Timestamp("2026-12-16"), 0,
                              delays=(5, 15, 45), sleep=slept.append)
    assert msgs == ["msg"]
    assert len(slept) == 3
    for wait, base in zip(slept, (5, 15, 45)):
        assert 0.75 * base <= wait <= 1.25 * base  # jittered, so 8 workers don't retry together


def test_fetch_step_gives_up_after_last_delay(flaky):
    flaky["failures"] = 9
    slept = []
    with pytest.raises(RuntimeError, match="503"):
        sources.fetch_step(sources.MODELS["ecmwf"], pd.Timestamp("2026-12-16"), 0,
                           delays=(5, 15), sleep=slept.append)
    assert len(slept) == 2


class MirrorHerbie:
    """Picks the first source in `priority`, like Herbie; downloads fail at the sources in `broken`."""

    def __init__(self, priority, broken, tmp_path, tried):
        self.grib_source = priority[0]
        self.grib = self.idx = "present"
        self.broken, self.tmp_path = broken, tmp_path
        tried.append(self.grib_source)

    def download(self, search, verbose=False, overwrite=True):
        if self.grib_source in self.broken:
            raise RuntimeError(f"503 Server Error at {self.grib_source}")
        path = self.tmp_path / f"{self.grib_source}.grib2"
        path.write_bytes(b"grib")
        return path


def test_fetch_step_moves_a_failing_mirror_to_the_back(monkeypatch, tmp_path):
    tried = []
    monkeypatch.setattr(sources, "herbie", lambda spec, init, fhr, priority=None:
                        MirrorHerbie(priority, {"ecmwf", "aws"}, tmp_path, tried))
    monkeypatch.setattr(sources, "read_messages", lambda path: [path.stem])
    msgs = sources.fetch_step(sources.MODELS["ecmwf"], pd.Timestamp("2026-12-16 12:00"), 6,
                              delays=(5, 15, 45), sleep=lambda s: None)
    assert msgs == ["azure"]
    assert tried == ["ecmwf", "aws", "azure"]  # each broken mirror tried once, then Azure
