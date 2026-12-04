"""Generate spec/fixtures/ (spec §8). Run once; the output is checked in.

    uv run python tools/make_spec_fixtures.py

Values come from simple formulas so they can be reasoned about by hand; the
expected values written to expected.json are the Float16-rounded values.
"""

from __future__ import annotations

import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline import writer  # noqa: E402

FIXTURES = Path(__file__).resolve().parents[2] / "spec" / "fixtures"
NX, NY = 10, 8
RUN = "2026120100"
GRID = {"lon_min": -100.0, "lat_max": 40.0, "dlon": 1.0, "dlat": 1.0, "nx": NX, "ny": NY}


def t2m(fhr: int) -> np.ndarray:
    j, i = np.mgrid[0:NY, 0:NX]
    v = -20.0 + 0.5 * i + 3.0 * j + fhr + 0.123  # negatives; 0.123 forces Float16 rounding
    v[2, 3] = np.nan  # one missing point
    return v


def apcp(fhr: int) -> np.ndarray:
    """Total since init (spec §5 accum): never decreases with fhr."""
    j, i = np.mgrid[0:NY, 0:NX]
    v = 0.1 * (i + 10 * j) * fhr  # 0 at the NW corner, grows south/east
    v[0, 9] = 999.7 + fhr  # large total with coarse Float16 spacing (0.5)
    return v


def main():
    for old in ("v2", writer.PREFIX):
        if (FIXTURES / old).exists():
            shutil.rmtree(FIXTURES / old)
    root = FIXTURES / writer.PREFIX
    expected: dict = {"grid": GRID, "files": {}, "windows": {}}
    spots = [(0, 0), (2, 3), (7, 9), (0, 9), (4, 5)]

    def as_json(dec: np.ndarray) -> dict:
        return {"values": [[None if np.isnan(x) else float(x) for x in row] for row in dec],
                "spot_checks": [{"row": r, "col": c,
                                 "value": None if np.isnan(dec[r, c]) else float(dec[r, c])}
                                for r, c in spots]}

    def put(field_id: str, fhr: int, values: np.ndarray):
        writer.write_grid(FIXTURES, "gfs", RUN, field_id, fhr, values)
        path = writer.grid_path(FIXTURES, "gfs", RUN, field_id, fhr)
        dec = writer.decode_grid(path.read_bytes(), NX, NY).astype(np.float64)
        rel = str(path.relative_to(FIXTURES))
        expected["files"][rel] = {"decompressed_bytes": NX * NY * 2, **as_json(dec)}
        return writer.decode_grid(path.read_bytes(), NX, NY).astype(np.float32)

    for f in (0, 1, 3):
        put("t2m", f, t2m(f))
    # totals since init at f001 and f003; no f000 file (it is 0 by definition, spec §1)
    acc = {0: np.zeros((NY, NX), np.float32), 1: put("apcp", 1, apcp(1)), 3: put("apcp", 3, apcp(3))}
    # spec §5 window totals: acc[hi] - acc[lo] in float32, clamped >= 0 (NaN stays NaN)
    for lo, hi in ((0, 3), (1, 3)):
        w = np.maximum(acc[hi] - acc[lo], np.float32(0))
        expected["windows"][f"gfs/{RUN}/apcp/f{lo:03d}-f{hi:03d}"] = {"from": lo, "to": hi, **as_json(w)}

    entry = writer.RunEntry(run=RUN, complete=True, steps=[0, 1, 3])
    fields = {"t2m": {"units": "°C", "kind": "instant"}, "apcp": {"units": "mm", "kind": "accum"}}
    writer.publish_run(FIXTURES, "gfs", GRID, fields, entry,
                       now=datetime(2026, 12, 1, 6, 0, tzinfo=timezone.utc))
    (FIXTURES / ".lock").unlink(missing_ok=True)
    (FIXTURES / "expected.json").write_text(json.dumps(expected, indent=1) + "\n")
    print(f"wrote {FIXTURES}")


if __name__ == "__main__":
    main()
