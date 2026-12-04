"""tools/v2_to_v3.py on a tiny hand-built v2 tree."""

import importlib.util
import json
import zlib
from pathlib import Path

import numpy as np

from pipeline import verify, writer

_spec = importlib.util.spec_from_file_location(
    "v2_to_v3", Path(__file__).resolve().parents[1] / "tools" / "v2_to_v3.py")
v2_to_v3 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(v2_to_v3)

GRID = {"lon_min": 0.0, "lat_max": 1.0, "dlon": 1.0, "dlat": 1.0, "nx": 3, "ny": 2}


def _put(path: Path, a: np.ndarray):
    path.parent.mkdir(parents=True, exist_ok=True)
    c = zlib.compressobj(level=9, wbits=-15)
    path.write_bytes(c.compress(np.asarray(a, "<f2").tobytes()) + c.flush())


def test_convert(tmp_path):
    v2, run, steps = tmp_path / "v2", "2026120100", [0, 1, 3]
    periods = {1: np.array([[1.0, 0, np.nan], [0.5, 2, 0]]), 3: np.array([[0.25, 0, np.nan], [0.5, 1, 0]])}
    for s in steps:
        _put(v2 / "hrrr" / run / "t2m" / f"f{s:03d}.bin", np.full((2, 3), float(s)))
    for s, a in periods.items():
        _put(v2 / "hrrr" / run / "apcp" / f"f{s:03d}.bin", a)
    (v2 / "manifest.json").write_text(json.dumps({
        "format_version": 2, "generated_at": "x", "grids": {"hrrr": GRID},
        "fields": {"t2m": {"units": "°C", "kind": "instant", "models": ["hrrr"]},
                   "apcp": {"units": "mm", "kind": "period", "models": ["hrrr"]}},
        "models": {"hrrr": {"runs": [{"run": run, "complete": True, "steps": steps,
                                     "period_hours": {"apcp": [1, 2]}}]}}}))

    m = v2_to_v3.convert(tmp_path)
    assert m["format_version"] == 3 and m["fields"]["apcp"]["kind"] == "accum"
    assert m["models"]["hrrr"]["runs"][0] == {"run": run, "complete": True, "steps": steps}
    rd = lambda f, s: writer.decode_grid(writer.grid_path(tmp_path, "hrrr", run, f, s).read_bytes(), 3, 2)
    np.testing.assert_array_equal(rd("apcp", 1), periods[1].astype("<f2"))
    np.testing.assert_array_equal(rd("apcp", 3), (periods[1] + periods[3]).astype("<f2"))
    assert not writer.grid_path(tmp_path, "hrrr", run, "apcp", 0).exists()
    assert writer.grid_path(tmp_path, "hrrr", run, "t2m", 3).stat().st_ino == \
        (v2 / "hrrr" / run / "t2m" / "f003.bin").stat().st_ino  # hard link
    verify.ROOT = "v3"
    verify.RANGES.setdefault("t2m", (-60, 55))
    assert verify.check(tmp_path) == 0
