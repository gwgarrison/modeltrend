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
    monkeypatch.setattr(sources, "herbie", lambda spec, init, fhr: FlakyHerbie(state, tmp_path))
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
