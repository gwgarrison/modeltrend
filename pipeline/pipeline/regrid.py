"""Model native grids -> spec grids (spec §3)."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pyproj

SPEC_GRIDS = {
    "gfs":   {"lon_min": -126.0, "lat_max": 51.0, "dlon": 0.25, "dlat": 0.25, "nx": 241, "ny": 117},
    "ecmwf": {"lon_min": -126.0, "lat_max": 51.0, "dlon": 0.25, "dlat": 0.25, "nx": 241, "ny": 117},
    "hrrr":  {"lon_min": -126.0, "lat_max": 51.0, "dlon": 0.05, "dlat": 0.05, "nx": 1201, "ny": 581},
}


def target_lonlat(target: dict) -> tuple[np.ndarray, np.ndarray]:
    """1-D lon (west->east) and lat (north->south) of spec grid cell centers."""
    lon = target["lon_min"] + np.arange(target["nx"]) * target["dlon"]
    lat = target["lat_max"] - np.arange(target["ny"]) * target["dlat"]
    return lon, lat


def _key(x: np.ndarray) -> np.ndarray:
    return np.round(np.asarray(x, dtype=np.float64) * 1e4).astype(np.int64)


class LatLonCropper:
    """Exact sub-selection of a regular lat-lon grid that contains every spec point."""

    def __init__(self, grid: dict, target: dict):
        if grid["gridType"] != "regular_ll":
            raise ValueError(grid["gridType"])
        ni, nj = grid["Ni"], grid["Nj"]
        di, dj = grid["iDirectionIncrementInDegrees"], grid["jDirectionIncrementInDegrees"]
        lon = (grid["longitudeOfFirstGridPointInDegrees"] + np.arange(ni) * di + 180.0) % 360.0 - 180.0
        sign = 1.0 if grid["jScansPositively"] else -1.0
        lat = grid["latitudeOfFirstGridPointInDegrees"] + sign * np.arange(nj) * dj
        tlon, tlat = target_lonlat(target)
        col_of = {k: i for i, k in enumerate(_key(lon))}
        row_of = {k: j for j, k in enumerate(_key(lat))}
        try:
            self.cols = np.array([col_of[k] for k in _key(tlon)])
            self.rows = np.array([row_of[k] for k in _key(tlat)])
        except KeyError as e:
            raise ValueError(f"source grid has no point at spec coordinate {e.args[0] / 1e4}") from None
        self.shape = (target["ny"], target["nx"])

    def __call__(self, values: np.ndarray) -> np.ndarray:
        return values[np.ix_(self.rows, self.cols)]


@dataclass
class _Bilinear:
    i0: np.ndarray
    j0: np.ndarray
    wx: np.ndarray
    wy: np.ndarray
    valid: np.ndarray


class LambertRegridder:
    """Bilinear interpolation from a GRIB2 Lambert conformal grid to a spec lat-lon grid.

    The native grid is regular in projected (x, y), so each target point is projected
    once to fractional native indices; weights are reused for every field and step.
    Targets outside the native domain get NaN.
    """

    def __init__(self, grid: dict, target: dict):
        if grid["gridType"] != "lambert":
            raise ValueError(grid["gridType"])
        if not grid["jScansPositively"]:
            raise ValueError("expected jScansPositively=1 (south->north rows)")
        shape = grid["shapeOfTheEarth"]
        radius = {0: 6367470.0, 6: 6371229.0}.get(shape) or (float(grid["radius"]) if shape == 1 else None)
        if radius is None:
            raise ValueError(f"unsupported shapeOfTheEarth {shape} (only spherical earths)")
        self.proj = pyproj.Proj(proj="lcc", lat_1=grid["Latin1InDegrees"], lat_2=grid["Latin2InDegrees"],
                                lat_0=grid["LaDInDegrees"], lon_0=grid["LoVInDegrees"], R=radius)
        self.nx, self.ny = grid["Nx"], grid["Ny"]
        self.dx, self.dy = grid["DxInMetres"], grid["DyInMetres"]
        self.x0, self.y0 = self.proj(grid["longitudeOfFirstGridPointInDegrees"],
                                     grid["latitudeOfFirstGridPointInDegrees"])
        tlon, tlat = target_lonlat(target)
        lon2, lat2 = np.meshgrid(tlon, tlat)
        fi, fj = self.fractional_index(lon2, lat2)
        valid = (fi >= 0) & (fi <= self.nx - 1) & (fj >= 0) & (fj <= self.ny - 1)
        i0 = np.clip(np.floor(fi), 0, self.nx - 2).astype(np.int64)
        j0 = np.clip(np.floor(fj), 0, self.ny - 2).astype(np.int64)
        self.w = _Bilinear(i0=i0, j0=j0, wx=np.where(valid, fi - i0, 0.0), wy=np.where(valid, fj - j0, 0.0),
                           valid=valid)
        self.shape = (target["ny"], target["nx"])

    def fractional_index(self, lon, lat) -> tuple[np.ndarray, np.ndarray]:
        x, y = self.proj(lon, lat)
        return (np.asarray(x) - self.x0) / self.dx, (np.asarray(y) - self.y0) / self.dy

    def __call__(self, values: np.ndarray) -> np.ndarray:
        if values.shape != (self.ny, self.nx):
            raise ValueError(f"values {values.shape} != native {(self.ny, self.nx)}")
        w = self.w
        v00 = values[w.j0, w.i0]
        v10 = values[w.j0, w.i0 + 1]
        v01 = values[w.j0 + 1, w.i0]
        v11 = values[w.j0 + 1, w.i0 + 1]
        out = (v00 * (1 - w.wx) * (1 - w.wy) + v10 * w.wx * (1 - w.wy)
               + v01 * (1 - w.wx) * w.wy + v11 * w.wx * w.wy)
        return np.where(w.valid, out, np.nan)


def make_regridder(grid: dict, model: str):
    target = SPEC_GRIDS[model]
    if grid["gridType"] == "regular_ll":
        return LatLonCropper(grid, target)
    if grid["gridType"] == "lambert":
        return LambertRegridder(grid, target)
    raise ValueError(grid["gridType"])
