"""Decode spec/fixtures/ independently of pipeline.writer (spec §8)."""

import json
import math
import zlib
from pathlib import Path

import numpy as np
import pytest

FIX = Path(__file__).resolve().parents[2] / "spec" / "fixtures"
EXPECTED = json.loads((FIX / "expected.json").read_text())


def _decode(path: Path, nx: int, ny: int) -> np.ndarray:
    d = zlib.decompressobj(wbits=-15)
    raw = d.decompress(path.read_bytes()) + d.flush()
    assert len(raw) == nx * ny * 2
    return np.frombuffer(raw, dtype="<f2").reshape(ny, nx)


def test_manifest_shape():
    m = json.loads((FIX / "v3" / "manifest.json").read_text())
    assert m["format_version"] == 3
    g = m["grids"]["gfs"]
    assert (g["nx"], g["ny"]) == (10, 8)
    run = m["models"]["gfs"]["runs"][0]
    assert run["steps"] == [0, 1, 3]
    assert set(run) == {"run", "complete", "steps"}  # v3: no period_hours
    assert m["fields"]["apcp"] == {"units": "mm", "kind": "accum", "models": ["gfs"]}
    assert m["fields"]["t2m"]["kind"] == "instant"


def test_file_presence_rule():
    base = FIX / "v3" / "gfs" / "2026120100"
    assert sorted(p.name for p in (base / "t2m").iterdir()) == ["f000.bin", "f001.bin", "f003.bin"]
    assert sorted(p.name for p in (base / "apcp").iterdir()) == ["f001.bin", "f003.bin"]


@pytest.mark.parametrize("rel", sorted(EXPECTED["files"]))
def test_values(rel):
    g = EXPECTED["grid"]
    exp = EXPECTED["files"][rel]
    a = _decode(FIX / rel, g["nx"], g["ny"])
    for row_a, row_e in zip(a, exp["values"]):
        for x, e in zip(row_a, row_e):
            if e is None:
                assert math.isnan(x)
            else:
                assert float(x) == e
    for s in exp["spot_checks"]:
        x = float(a[s["row"], s["col"]])
        assert math.isnan(x) if s["value"] is None else x == s["value"]


def test_known_values_by_hand():
    # t2m f000 at (0,0) = -20 + 0.123 -> Float16 -19.875; (2,3) is NaN
    a = _decode(FIX / "v3/gfs/2026120100/t2m/f000.bin", 10, 8)
    assert float(a[0, 0]) == -19.875
    assert math.isnan(a[2, 3])
    # apcp total at f001, (0,9) = 1000.7 -> Float16 spacing 0.5 -> 1000.5; f003: 1002.7 -> 1002.5
    p1 = _decode(FIX / "v3/gfs/2026120100/apcp/f001.bin", 10, 8)
    p3 = _decode(FIX / "v3/gfs/2026120100/apcp/f003.bin", 10, 8)
    assert float(p1[0, 9]) == 1000.5 and float(p3[0, 9]) == 1002.5


def _check(a, exp):
    for row_a, row_e in zip(a, exp["values"]):
        for x, e in zip(row_a, row_e):
            assert math.isnan(x) if e is None else float(x) == e
    for s in exp["spot_checks"]:
        x = float(a[s["row"], s["col"]])
        assert math.isnan(x) if s["value"] is None else x == s["value"]


@pytest.mark.parametrize("key", sorted(EXPECTED["windows"]))
def test_window_totals(key):
    """Spec §5: acc[to] - acc[from] in float32, clamped >= 0; acc[0] = 0 with no file."""
    g = EXPECTED["grid"]
    w = EXPECTED["windows"][key]
    model, run, field, _ = key.split("/")

    def acc(f):
        if f == 0:
            return np.zeros((g["ny"], g["nx"]), np.float32)
        return _decode(FIX / "v3" / model / run / field / f"f{f:03d}.bin", g["nx"], g["ny"]).astype(np.float32)

    _check(np.maximum(acc(w["to"]) - acc(w["from"]), np.float32(0)), w)


def test_accum_never_decreases():
    p1 = _decode(FIX / "v3/gfs/2026120100/apcp/f001.bin", 10, 8)
    p3 = _decode(FIX / "v3/gfs/2026120100/apcp/f003.bin", 10, 8)
    assert (p3 >= p1).all() and (p1 >= 0).all()
