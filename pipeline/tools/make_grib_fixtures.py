"""Generate spec/fixtures/grib/: tiny GRIB2 files cropped from real model output.

    uv run python tools/make_grib_fixtures.py

Run once (needs network); the output is checked in. Each file holds the messages
of one forecast step, cropped to a 6 x 5 sub-grid and re-packed as simple packing,
so it is a few KB but keeps every real GRIB key the decoder relies on
(shortName, level, stepType, start/end step, units, grid geometry).
"""

from __future__ import annotations

import sys
from pathlib import Path

import eccodes
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline.sources import MODELS, herbie  # noqa: E402

OUT = Path(__file__).resolve().parents[2] / "spec" / "fixtures" / "grib"
RUN = pd.Timestamp("2026-12-01 12:00")
NI, NJ = 6, 5

# (file name, model, fhr, idx search)
JOBS = [
    ("gfs_f006.grib2", "gfs", 6, None),      # duplicate 0-6 APCP, CSNOW 0-6 avg
    ("gfs_f009.grib2", "gfs", 9, r":APCP:surface:|:CSNOW:surface:6-9 hour ave|:TMP:2 m above ground:"),
    ("gfs_f120.grib2", "gfs", 120, r":APCP:surface:"),  # "0-5 day acc" + 114-120 bucket
    ("ecmwf_f150.grib2", "ecmwf", 150, None),
    ("hrrr_f002.grib2", "hrrr", 2, r":APCP:surface:|:CSNOW:surface:2 hour fcst:|:REFC:|:TMP:2 m above ground:"),
]

# GFS/ECMWF crop: around Denver, 0.25°; i0/j0 found from the full grid
LATLON_BOX = {"lat_n": 40.0, "lon_w": -105.0}


def crop_message(gid) -> int:
    grid_type = eccodes.codes_get(gid, "gridType")
    vals = eccodes.codes_get_values(gid)
    new = eccodes.codes_clone(gid)
    if grid_type == "regular_ll":
        ni, nj = eccodes.codes_get(gid, "Ni"), eccodes.codes_get(gid, "Nj")
        lat0 = eccodes.codes_get(gid, "latitudeOfFirstGridPointInDegrees")
        lon0 = eccodes.codes_get(gid, "longitudeOfFirstGridPointInDegrees")
        d = eccodes.codes_get(gid, "iDirectionIncrementInDegrees")
        j0 = int(round((lat0 - LATLON_BOX["lat_n"]) / d))
        i0 = int(round(((LATLON_BOX["lon_w"] - lon0) % 360) / d))
        sub = vals.reshape(nj, ni)[j0:j0 + NJ, i0:i0 + NI]
        lat_n = lat0 - j0 * d
        lon_w = (lon0 + i0 * d) % 360
        eccodes.codes_set(new, "packingType", "grid_simple")
        for k, v in (("Ni", NI), ("Nj", NJ)):
            eccodes.codes_set(new, k, v)
        eccodes.codes_set(new, "latitudeOfFirstGridPointInDegrees", lat_n)
        eccodes.codes_set(new, "longitudeOfFirstGridPointInDegrees", lon_w)
        eccodes.codes_set(new, "latitudeOfLastGridPointInDegrees", lat_n - (NJ - 1) * d)
        eccodes.codes_set(new, "longitudeOfLastGridPointInDegrees", (lon_w + (NI - 1) * d) % 360)
    elif grid_type == "lambert":
        nx, ny = eccodes.codes_get(gid, "Nx"), eccodes.codes_get(gid, "Ny")
        sub = vals.reshape(ny, nx)[:NJ, :NI]  # keep the real SW corner so geometry stays valid
        eccodes.codes_set(new, "packingType", "grid_simple")
        eccodes.codes_set(new, "Nx", NI)
        eccodes.codes_set(new, "Ny", NJ)
    else:
        raise ValueError(grid_type)
    eccodes.codes_set_values(new, np.ascontiguousarray(sub).ravel())
    return new


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for name, model, fhr, search in JOBS:
        spec = MODELS[model]
        H = herbie(spec, RUN, fhr)
        src = Path(H.download(search or spec.search, verbose=False, overwrite=True))
        dest = OUT / name
        n = 0
        with open(src, "rb") as fin, open(dest, "wb") as fout:
            while (gid := eccodes.codes_grib_new_from_file(fin)) is not None:
                new = crop_message(gid)
                eccodes.codes_write(new, fout)
                eccodes.codes_release(new)
                eccodes.codes_release(gid)
                n += 1
        src.unlink()
        print(f"{dest.name}: {n} messages, {dest.stat().st_size} bytes")


if __name__ == "__main__":
    main()
