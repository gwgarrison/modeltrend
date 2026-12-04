"""Phase 1 prototype: GFS run-to-run trend of total precip at one valid time.

Throwaway. Writes PNGs only (no spec-format grids). It does follow spec §5:
every run is summed over the SAME window [newest run init, valid].

    uv run python prototype/gfs_trend.py --valid 2026120618 --runs 4 --point 40.0,-105.0
"""

from __future__ import annotations

import argparse
import re
import warnings
from dataclasses import dataclass
from pathlib import Path

import cartopy.crs as ccrs
import cartopy.feature as cfeature
import matplotlib

matplotlib.use("Agg")
import matplotlib.colors as mcolors
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from herbie import Herbie

warnings.filterwarnings("ignore", category=FutureWarning)

# Spec §3 domain (cell centers)
LON_MIN, LON_MAX, LAT_MIN, LAT_MAX = -126.0, -66.0, 22.0, 51.0
NX, NY = 241, 117
MM_PER_IN = 25.4
PRIORITY = ["aws", "nomads"]
SAVE_DIR = Path("~/.cache/herbie").expanduser()  # never Herbie's default ~/data

# Running-total APCP: "0-9 hour acc" or "0-3 day acc" (never the 6 h bucket "6-9 hour acc")
APCP_TOTAL = r":APCP:surface:0-\d+ (?:hour|day) acc"
_RANGE = re.compile(r":APCP:surface:0-(\d+) (hour|day) acc")

# NWS-style precip scale (inches)
PRECIP_LEVELS = [0.01, 0.1, 0.25, 0.5, 0.75, 1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10]
PRECIP_COLORS = [
    "#04e9e7", "#019ff4", "#0300f4", "#02fd02", "#01c501", "#008e00", "#fdf802",
    "#e5bc00", "#fd9500", "#fd0000", "#d40000", "#bc0000", "#f800fd", "#9854c6",
]


@dataclass
class Run:
    init: pd.Timestamp
    fhr_valid: int
    fhr_window: int  # forecast hour of window_start for this run (0 for newest)
    total_mm: np.ndarray | None = None


def herbie(init: pd.Timestamp, fhr: int) -> Herbie:
    return Herbie(init, model="gfs", product="pgrb2.0p25", fxx=fhr,
                  priority=PRIORITY, save_dir=SAVE_DIR, verbose=False)


def valid_gfs_fhr(fhr: int) -> bool:
    return 0 <= fhr <= 120 or (120 < fhr <= 384 and fhr % 3 == 0)


def exists(init: pd.Timestamp, fhr: int) -> bool:
    try:
        return herbie(init, fhr).grib is not None
    except Exception:
        return False


def find_runs(n: int, valid: pd.Timestamp | None, lookback_cycles: int = 12) -> tuple[list[Run], pd.Timestamp]:
    """Newest n cycles (6 h apart) that have the file for `valid`. Newest first."""
    cycle = pd.Timestamp.now("UTC").tz_localize(None).floor("6h")
    found: list[pd.Timestamp] = []
    for _ in range(lookback_cycles):
        if valid is None and not found:
            # default valid = newest available run + 72 h
            v = cycle + pd.Timedelta(hours=72)
        else:
            v = valid if valid is not None else found[0] + pd.Timedelta(hours=72)
        fhr = int((v - cycle) / pd.Timedelta(hours=1))
        if valid_gfs_fhr(fhr) and fhr > 0 and exists(cycle, fhr):
            found.append(cycle)
            if valid is None:
                valid = v
            if len(found) == n:
                break
        else:
            print(f"  skip {cycle:%Y%m%d%H} f{fhr:03d} (not available or not a GFS output hour)")
        cycle -= pd.Timedelta(hours=6)
    if len(found) < n:
        raise SystemExit(f"Only found {len(found)} usable GFS runs for valid {valid}; need {n}.")
    newest = found[0]
    runs = [Run(init=c,
                fhr_valid=int((valid - c) / pd.Timedelta(hours=1)),
                fhr_window=int((newest - c) / pd.Timedelta(hours=1)))
            for c in found]
    return runs, valid


def fetch_apcp_total(init: pd.Timestamp, fhr: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """APCP accumulated from init to init+fhr (mm), cropped to the spec domain."""
    H = herbie(init, fhr)
    inv = H.inventory(APCP_TOTAL)
    if len(inv) == 0:
        raise RuntimeError(f"No running-total APCP in {init:%Y%m%d%H} f{fhr:03d}")
    for line in inv["search_this"]:
        n, unit = _RANGE.search(line).groups()
        hours = int(n) * (24 if unit == "day" else 1)
        assert hours == fhr, f"APCP range {line!r} != 0-{fhr}h"
    ds = H.xarray(APCP_TOTAL, remove_grib=False)
    if isinstance(ds, list):  # f006: bucket and total are identical "0-6 hour" messages
        ds = ds[0]
    var = next(iter(ds.data_vars))
    da = ds[var]
    if da.ndim > 2:
        da = da.isel({d: 0 for d in da.dims if d not in ("latitude", "longitude")})
    return crop_conus(da)


def crop_conus(da) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    da = da.assign_coords(longitude=((da.longitude + 180) % 360) - 180).sortby("longitude")
    da = da.sortby("latitude", ascending=False)  # north -> south, as in spec §2
    da = da.sel(longitude=slice(LON_MIN, LON_MAX), latitude=slice(LAT_MAX, LAT_MIN))
    vals = da.values.astype(np.float64)
    assert vals.shape == (NY, NX), f"cropped shape {vals.shape} != {(NY, NX)}"
    return vals, da.latitude.values, da.longitude.values


def window_total(run: Run) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    a_valid, lat, lon = fetch_apcp_total(run.init, run.fhr_valid)
    if run.fhr_window == 0:
        a_start = np.zeros_like(a_valid)
    else:
        a_start, _, _ = fetch_apcp_total(run.init, run.fhr_window)
    total = a_valid - a_start
    neg = total < -0.5
    if neg.any():
        print(f"  WARN {run.init:%Y%m%d%H}: {neg.sum()} points < -0.5 mm (min {total.min():.2f})")
    return np.clip(total, 0, None), lat, lon


# ---------- plotting ----------

PROJ = ccrs.LambertConformal(central_longitude=-96, central_latitude=39,
                             standard_parallels=(33, 45))


def _map_axes(ax):
    ax.set_extent([-121, -71, 23, 50], crs=ccrs.PlateCarree())
    ax.add_feature(cfeature.COASTLINE.with_scale("50m"), linewidth=0.5)
    ax.add_feature(cfeature.BORDERS.with_scale("50m"), linewidth=0.5)
    ax.add_feature(cfeature.STATES.with_scale("50m"), linewidth=0.3, edgecolor="0.4")


def _draw_precip(ax, lon, lat, mm):
    cmap = mcolors.ListedColormap(PRECIP_COLORS)
    norm = mcolors.BoundaryNorm(PRECIP_LEVELS, cmap.N)
    inches = np.where(mm / MM_PER_IN >= PRECIP_LEVELS[0], mm / MM_PER_IN, np.nan)
    return ax.pcolormesh(lon, lat, inches, cmap=cmap, norm=norm,
                         transform=ccrs.PlateCarree(), shading="nearest")


def _draw_diff(ax, lon, lat, diff_mm, lim_in):
    return ax.pcolormesh(lon, lat, diff_mm / MM_PER_IN, cmap="RdBu", vmin=-lim_in, vmax=lim_in,
                         transform=ccrs.PlateCarree(), shading="nearest")


def run_label(init: pd.Timestamp) -> str:
    return f"GFS {init:%HZ %a %d %b}"


def window_label(start: pd.Timestamp, valid: pd.Timestamp) -> str:
    return f"Total precip {start:%Hz %a} → {valid:%Hz %a %d %b}"


def plot_field(path: Path, run: Run, lon, lat, title_window: str):
    fig = plt.figure(figsize=(10, 6.5))
    ax = fig.add_subplot(1, 1, 1, projection=PROJ)
    _map_axes(ax)
    m = _draw_precip(ax, lon, lat, run.total_mm)
    fig.colorbar(m, ax=ax, orientation="horizontal", pad=0.03, shrink=0.8, label="inches")
    ax.set_title(f"{run_label(run.init)} (f{run.fhr_valid:03d})\n{title_window}", fontsize=11)
    fig.savefig(path, dpi=110, bbox_inches="tight")
    plt.close(fig)


def diff_limit(diffs_mm: list[np.ndarray]) -> float:
    """Symmetric color limit (inches) shared by all diff maps: 99th pct of |diff|, min 0.1"."""
    allabs = np.concatenate([np.abs(d).ravel() for d in diffs_mm]) / MM_PER_IN
    return max(0.1, float(np.nanpercentile(allabs, 99)))


def plot_diff(path: Path, newest: Run, older: Run, lon, lat, lim_in: float, title_window: str):
    fig = plt.figure(figsize=(10, 6.5))
    ax = fig.add_subplot(1, 1, 1, projection=PROJ)
    _map_axes(ax)
    m = _draw_diff(ax, lon, lat, newest.total_mm - older.total_mm, lim_in)
    fig.colorbar(m, ax=ax, orientation="horizontal", pad=0.03, shrink=0.8,
                 label="inches (blue = newest run wetter, red = drier)")
    ax.set_title(f"{run_label(newest.init)} minus {run_label(older.init)}\n{title_window}",
                 fontsize=11)
    fig.savefig(path, dpi=110, bbox_inches="tight")
    plt.close(fig)


def plot_panel(path: Path, runs: list[Run], lon, lat, lim_in: float, title_window: str):
    """Top row: runs oldest -> newest. Bottom row: newest minus each older run."""
    oldest_first = runs[::-1]
    n = len(runs)
    fig = plt.figure(figsize=(4.2 * n, 6.6))
    for i, r in enumerate(oldest_first):
        ax = fig.add_subplot(2, n, i + 1, projection=PROJ)
        _map_axes(ax)
        pm = _draw_precip(ax, lon, lat, r.total_mm)
        ax.set_title(run_label(r.init), fontsize=10)
    newest = runs[0]
    for i, r in enumerate(oldest_first[:-1]):
        ax = fig.add_subplot(2, n, n + i + 1, projection=PROJ)
        _map_axes(ax)
        dm = _draw_diff(ax, lon, lat, newest.total_mm - r.total_mm, lim_in)
        ax.set_title(f"newest − {r.init:%HZ %a}", fontsize=10)
    axes = fig.axes
    fig.colorbar(pm, ax=axes[:n], orientation="vertical", shrink=0.9, pad=0.01, label="precip (in)")
    cax = fig.add_subplot(2, n, 2 * n)  # empty bottom-right cell holds the diff scale
    cax.set_box_aspect(0.06)
    fig.colorbar(dm, cax=cax, orientation="horizontal",
                 label="newest − older (in)\nblue = newest wetter, red = drier")
    fig.suptitle(title_window + "  (each run summed over the same window)", fontsize=12)
    fig.savefig(path, dpi=100, bbox_inches="tight")
    plt.close(fig)


# ---------- main ----------

def parse_args():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--valid", help="valid time UTC, YYYYMMDDHH (default: newest run + 72 h)")
    p.add_argument("--runs", type=int, default=4)
    p.add_argument("--point", help="lat,lon for a headline readout, e.g. 40.0,-105.0")
    p.add_argument("--out", default=str(Path(__file__).resolve().parents[1] / "out" / "prototype"))
    return p.parse_args()


def main():
    args = parse_args()
    valid = pd.Timestamp(pd.to_datetime(args.valid, format="%Y%m%d%H")) if args.valid else None
    print("Finding GFS runs...")
    runs, valid = find_runs(args.runs, valid)
    window_start = runs[0].init
    title_window = window_label(window_start, valid)
    print(f"Valid {valid:%Y-%m-%d %HZ}; window [{window_start:%Y-%m-%d %HZ}, {valid:%Y-%m-%d %HZ}]")

    lat = lon = None
    for r in runs:
        start = f"A(f{r.fhr_window:03d})" if r.fhr_window else "0 (window starts at init)"
        print(f"  {r.init:%Y%m%d%H}: A(f{r.fhr_valid:03d}) - {start} ...", flush=True)
        r.total_mm, lat, lon = window_total(r)
        t = r.total_mm
        print(f"    shape {t.shape}  min {t.min():.2f}  max {t.max():.2f}  mean {t.mean():.3f} mm")

    assert np.all(runs[0].total_mm - runs[0].total_mm == 0)
    assert all(np.all(r.total_mm >= 0) for r in runs)

    out = Path(args.out) / f"{valid:%Y%m%d%H}"
    out.mkdir(parents=True, exist_ok=True)
    for r in runs:
        plot_field(out / f"run_{r.init:%Y%m%d%H}.png", r, lon, lat, title_window)
    diffs = [runs[0].total_mm - r.total_mm for r in runs[1:]]
    lim = diff_limit(diffs)
    for r in runs[1:]:
        plot_diff(out / f"diff_{runs[0].init:%Y%m%d%H}_minus_{r.init:%Y%m%d%H}.png",
                  runs[0], r, lon, lat, lim, title_window)
    plot_panel(out / "panel.png", runs, lon, lat, lim, title_window)
    print(f"Diff color limit ±{lim:.2f} in")

    if args.point:
        plat, plon = (float(x) for x in args.point.split(","))
        j = int(np.abs(lat - plat).argmin())
        i = int(np.abs(lon - plon).argmin())
        vals = [r.total_mm[j, i] / MM_PER_IN for r in runs[::-1]]
        seq = " → ".join(f"{v:.2f}″" for v in vals)
        print(f"\n{title_window} at {lat[j]:.2f},{lon[i]:.2f}: {seq}  "
              f"(last {len(runs)} GFS runs, oldest → newest)")

    print(f"\nWrote {out}")


if __name__ == "__main__":
    main()
