"""Check an output folder purely through the spec, like the app would read it.

    uv run python -m pipeline.verify ./out
    uv run python -m pipeline.verify ./out --png hrrr:t2m:6            # one field/step of the newest run
    uv run python -m pipeline.verify ./out --window gfs:2026120418     # apcp window totals, all runs
    uv run python -m pipeline.verify ./out --root v2 ...                # read an older layout (v2 periods)
    uv run python -m pipeline.verify b2 --quick [--window …]   # the bucket (B2_* env vars)
    uv run python -m pipeline.verify http://localhost:8000/ ...  # any HTTP base URL
        # remote: manifest + each model's newest step only (downloads are capped)
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request
import zlib
from pathlib import Path

import numpy as np
import pandas as pd

RANGES = {  # loose physical sanity bounds, spec units
    "t2m": (-60, 55), "z500": (450, 610), "apcp": (0, 2000), "snow10": (0, 2000),  # accum: up to 7-day totals
    "refc": (-60, 80), "gust": (0, 90),
}


ROOT = "v3"  # spec path prefix; --root v2 reads the previous layout for before/after comparisons


def _is_url(base) -> bool:
    return isinstance(base, str) and base.startswith(("http://", "https://"))


def _is_remote(base) -> bool:
    from .store import S3Store
    return _is_url(base) or isinstance(base, S3Store)


def read_bytes(base, rel: str) -> bytes:
    """`base` is a local folder, an HTTP base URL, or an S3Store (private bucket)."""
    from .store import S3Store
    if isinstance(base, S3Store):
        data = base.get(rel)
        if data is None:
            raise FileNotFoundError(rel)
        return data
    if _is_url(base):
        req = urllib.request.Request(base.rstrip("/") + "/" + rel, headers={"User-Agent": "modeltrend-verify"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise FileNotFoundError(rel) from e
            raise
    return (Path(base) / rel).read_bytes()


def read_manifest(base) -> dict:
    return json.loads(read_bytes(base, f"{ROOT}/manifest.json"))


def read_grid(base, grid: dict, model: str, run: str, field: str, fhr: int) -> np.ndarray:
    p = f"{ROOT}/{model}/{run}/{field}/f{fhr:03d}.bin"
    d = zlib.decompressobj(wbits=-15)
    raw = d.decompress(read_bytes(base, p)) + d.flush()
    if len(raw) != grid["nx"] * grid["ny"] * 2:
        raise ValueError(f"{p}: {len(raw)} bytes, expected {grid['nx'] * grid['ny'] * 2}")
    return np.frombuffer(raw, "<f2").reshape(grid["ny"], grid["nx"]).astype(np.float32)


def check(base: Path) -> int:
    m = read_manifest(base)
    errors = 0

    def err(msg):
        nonlocal errors
        errors += 1
        print("  ERROR", msg)

    if m["format_version"] != int(ROOT[1:]):
        err(f"format_version {m['format_version']}")
    print(f"manifest generated_at {m['generated_at']}")
    for model, mm in m["models"].items():
        grid = m["grids"][model]
        fields = [f for f, meta in m["fields"].items() if model in meta["models"]]
        runs = [r["run"] for r in mm["runs"]]
        if runs != sorted(runs, reverse=True) or len(runs) > 6:
            err(f"{model}: runs not newest-first or > 6: {runs}")
        on_disk = sorted(p.name for p in (base / ROOT / model).iterdir() if p.is_dir())
        if sorted(runs) != on_disk:
            err(f"{model}: run dirs on disk {on_disk} != manifest {runs}")
        for r in mm["runs"]:
            steps = r["steps"]
            nan_share, stats = [], {}
            for f in fields:
                kind = m["fields"][f]["kind"]
                skip_first = kind in ("accum", "period")
                if skip_first and (base / ROOT / model / r["run"] / f / f"f{steps[0]:03d}.bin").exists():
                    err(f"{model} {r['run']} {f}: has a file at steps[0] (spec §1)")
                lo, hi = RANGES[f]
                prev = None
                for k, s in enumerate(steps):
                    if skip_first and k == 0:
                        continue
                    try:
                        a = read_grid(base, grid, model, r["run"], f, s)
                    except FileNotFoundError:
                        err(f"{model} {r['run']} {f} f{s:03d}: missing")
                        continue
                    nan_share.append(np.isnan(a).mean())
                    if np.isnan(a).all():
                        err(f"{model} {r['run']} {f} f{s:03d}: all NaN")
                        continue
                    amin, amax = float(np.nanmin(a)), float(np.nanmax(a))
                    if amin < lo or amax > hi:
                        err(f"{model} {r['run']} {f} f{s:03d}: range {amin:.1f}..{amax:.1f} outside {lo}..{hi}")
                    if kind == "accum":  # spec §5: totals never decrease (NaN stays NaN)
                        if prev is not None:
                            if not np.array_equal(np.isnan(a), np.isnan(prev)):
                                err(f"{model} {r['run']} {f} f{s:03d}: NaN mask differs from previous step")
                            elif (a < prev).any():
                                err(f"{model} {r['run']} {f} f{s:03d}: total decreases at "
                                    f"{int((a < prev).sum())} points (max {float(np.nanmax(prev - a)):.3f})")
                        prev = a
                    smin, smax = stats.get(f, (np.inf, -np.inf))
                    stats[f] = (min(smin, amin), max(smax, amax))
            rng = "  ".join(f"{f} {a:.1f}..{b:.1f}" for f, (a, b) in stats.items())
            print(f"{model} {r['run']} complete={r['complete']} steps f{steps[0]:03d}-f{steps[-1]:03d} "
                  f"({len(steps)})  NaN share max {max(nan_share, default=0):.3f}\n    {rng}")
            if model in ("gfs", "ecmwf") and max(nan_share, default=0) > 0:
                err(f"{model} {r['run']}: NaNs on a lat-lon cropped grid")
    print("OK" if errors == 0 else f"{errors} ERRORS")
    return errors


def check_remote(base: str, quick: bool = False) -> int:
    """Published data, cheaply: manifest sanity + every field at each model's newest run's
    last listed step (one download per model and field; `quick`: one field per model)."""
    m = read_manifest(base)
    errors = 0
    if m["format_version"] != int(ROOT[1:]):
        print("  ERROR format_version", m["format_version"]); errors += 1
    print(f"manifest generated_at {m['generated_at']}")
    for model, mm in m["models"].items():
        runs = mm["runs"]
        if not runs:
            print(f"  ERROR {model}: no runs"); errors += 1
            continue
        r = runs[0]
        s = r["steps"][-1]
        parts = []
        fields = [f for f, meta in m["fields"].items() if model in meta["models"]]
        for f in (fields[:1] if quick else fields):
            try:
                a = read_grid(base, m["grids"][model], model, r["run"], f, s)
            except Exception as e:  # noqa: BLE001 - report and keep checking
                print(f"  ERROR {model} {r['run']} {f} f{s:03d}: {e}"); errors += 1
                continue
            lo, hi = RANGES[f]
            if np.isnan(a).all() or np.nanmin(a) < lo or np.nanmax(a) > hi:
                print(f"  ERROR {model} {r['run']} {f} f{s:03d}: bad values"); errors += 1
            parts.append(f"{f} {np.nanmin(a):.1f}..{np.nanmax(a):.1f}")
        print(f"{model} newest {r['run']} complete={r['complete']} f{s:03d} ({len(runs)} runs)\n    " + "  ".join(parts))
    print("OK" if errors == 0 else f"{errors} ERRORS")
    return errors


def window_totals(base: Path, model: str, valid: pd.Timestamp, field: str = "apcp"):
    """Totals over [newest init, valid] for every run, as the app computes them (spec §5):
    acc[hi] - acc[lo] in float32, clamped >= 0. With --root v2, sums the v2 period files."""
    m = read_manifest(base)
    grid = m["grids"][model]
    runs = m["models"][model]["runs"]
    ws = pd.Timestamp(pd.to_datetime(runs[0]["run"], format="%Y%m%d%H"))
    out = {}
    for r in runs:
        init = pd.Timestamp(pd.to_datetime(r["run"], format="%Y%m%d%H"))
        lo, hi = int((ws - init) / pd.Timedelta(hours=1)), int((valid - init) / pd.Timedelta(hours=1))
        if hi not in r["steps"] or lo not in r["steps"]:
            print(f"  {r['run']}: f{lo:03d}/f{hi:03d} not available, skipped")
            continue
        if ROOT == "v2":
            use = [s for s in r["steps"][1:] if lo < s <= hi]
            out[r["run"]] = sum(read_grid(base, grid, model, r["run"], field, s).astype(np.float64) for s in use)
            continue
        to = read_grid(base, grid, model, r["run"], field, hi)
        frm = read_grid(base, grid, model, r["run"], field, lo) if lo > 0 else np.zeros_like(to)
        out[r["run"]] = np.maximum(to - frm, 0).astype(np.float64)  # NaN stays NaN
    return out, grid, ws


def point_value(a: np.ndarray, grid: dict, lat: float, lon: float) -> float | None:
    """Bilinear lookup with the same rule as the app (ModelData Grid.value): None outside
    the grid or if any corner that carries weight is NaN."""
    fx = (lon - grid["lon_min"]) / grid["dlon"]
    fy = (grid["lat_max"] - lat) / grid["dlat"]
    if not (0 <= fx <= grid["nx"] - 1 and 0 <= fy <= grid["ny"] - 1):
        return None
    i0, j0 = min(int(fx), grid["nx"] - 2), min(int(fy), grid["ny"] - 2)
    wx, wy = fx - i0, fy - j0
    acc = 0.0
    for j, i, w in ((j0, i0, (1 - wx) * (1 - wy)), (j0, i0 + 1, wx * (1 - wy)),
                    (j0 + 1, i0, (1 - wx) * wy), (j0 + 1, i0 + 1, wx * wy)):
        if w > 0:
            if np.isnan(a[j, i]):
                return None
            acc += w * float(a[j, i])
    return acc


def png(base: Path, spec: str, dest: Path):
    import matplotlib
    matplotlib.use("Agg")
    import cartopy.crs as ccrs
    import cartopy.feature as cfeature
    import matplotlib.pyplot as plt

    model, field, fhr = spec.split(":")
    m = read_manifest(base)
    grid = m["grids"][model]
    run = m["models"][model]["runs"][0]["run"]
    a = read_grid(base, grid, model, run, field, int(fhr))
    lon = grid["lon_min"] + np.arange(grid["nx"]) * grid["dlon"]
    lat = grid["lat_max"] - np.arange(grid["ny"]) * grid["dlat"]
    proj = ccrs.LambertConformal(central_longitude=-96, central_latitude=39, standard_parallels=(33, 45))
    fig = plt.figure(figsize=(11, 7))
    ax = fig.add_subplot(1, 1, 1, projection=proj)
    ax.set_extent([-127, -65, 21, 52], crs=ccrs.PlateCarree())
    cmap = {"t2m": "RdYlBu_r", "z500": "viridis", "refc": "turbo", "gust": "YlOrRd",
            "apcp": "GnBu", "snow10": "PuBu"}[field]
    shown = np.where(a > 0, a, np.nan) if field in ("apcp", "snow10", "refc") else a
    pm = ax.pcolormesh(lon, lat, shown, cmap=cmap, transform=ccrs.PlateCarree(), shading="nearest")
    for feat, lw in ((cfeature.COASTLINE, .6), (cfeature.BORDERS, .5), (cfeature.STATES, .3)):
        ax.add_feature(feat.with_scale("50m"), linewidth=lw)
    units = m["fields"][field]["units"]
    fig.colorbar(pm, ax=ax, orientation="horizontal", pad=0.03, shrink=0.8, label=f"{field} ({units})")
    ax.set_title(f"{model} {run} {field} f{int(fhr):03d}  (decoded from v2 .bin)")
    dest.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(dest, dpi=100, bbox_inches="tight")
    plt.close(fig)
    print(f"wrote {dest}")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("out", help="local folder, http(s) base URL, or 'b2' (bucket from B2_* env vars)")
    p.add_argument("--png", action="append", default=[], help="model:field:fhr (newest run)")
    p.add_argument("--window", help="model:YYYYMMDDHH — print apcp window totals per run")
    p.add_argument("--point", help="lat,lon — with --window, print the app's headline numbers there")
    p.add_argument("--quick", action="store_true", help="URL mode: one field per model (fewest downloads)")
    p.add_argument("--root", default="v3", choices=["v2", "v3"], help="spec layout to read (default v3)")
    a = p.parse_args(argv)
    global ROOT
    ROOT = a.root
    if a.out == "b2":
        from .store import S3Store
        base = S3Store.from_env()
    else:
        base = a.out if _is_url(a.out) else Path(a.out)
    rc = check_remote(base, a.quick) if _is_remote(base) else check(base)
    for s in a.png:
        png(base, s, base / "debug" / f"{s.replace(':', '_')}.png")
    if a.window:
        model, v = a.window.split(":")
        totals, _, ws = window_totals(base, model, pd.Timestamp(pd.to_datetime(v, format="%Y%m%d%H")))
        print(f"{model} apcp window [{ws:%Y%m%d%H}, {v}]:")
        for run, t in totals.items():
            print(f"  {run}: min {t.min():.2f}  max {t.max():.2f}  mean {t.mean():.3f} mm")
        if a.point:
            plat, plon = (float(x) for x in a.point.split(","))
            g = read_manifest(base)["grids"][model]
            vals = [point_value(t, g, plat, plon) for t in list(totals.values())[::-1]]  # oldest first
            seq = " → ".join("–" if v is None else (f"{v / 25.4:.2f}″" if v / 25.4 < 1 else f"{v / 25.4:.1f}″")
                             for v in vals)
            print(f"  at {plat},{plon} (oldest → newest): {seq}")
    sys.exit(1 if rc else 0)


if __name__ == "__main__":
    main()
