# pipeline/ — Python producer

Reads model GRIB2 data, regrids, de-accumulates, and writes files exactly per
`../spec/data-format.md`. That spec wins over anything here.

## Stack
- Python 3.12, managed with `uv`
- `herbie-data` (download only the needed GRIB messages via `.idx` byte ranges)
- `xarray` + `cfgrib`/`eccodes` (decode), `numpy`
- `pyproj` + `scipy` or `pyresample` (HRRR Lambert → lat-lon, bilinear)
- `matplotlib` only for prototype/debug PNGs
- `pytest`

## Commands
```
uv sync
uv run pytest
uv run python -m pipeline.run --model gfs --run latest --out ./out   # [--backfill 6] [--max-fhr 12]
uv run python -m pipeline.verify ./out [--png hrrr:t2m:6] [--window gfs:2026120418 --point 39.1,-94.58]
uv run python tools/v2_to_v3.py ./out [--delete-v2]   # one-off: convert old v2 output to v3
uv run python -m pipeline.cron --out ./out --budget 10  # what the scheduled job runs (--store b2 in CI)
uv run python -m pipeline.verify https://<public base URL>/ --quick   # published data, few downloads
B2_ENDPOINT=… B2_KEY_ID=… B2_APP_KEY=… B2_BUCKET=… uv run python tools/sync_to_store.py ./out  # seed bucket
uv run python prototype/gfs_trend.py --valid 2026120618 --runs 4
```

## Layout
```
pipeline/
  prototype/gfs_trend.py   # phase 1: PNGs only, throwaway
  pipeline/
    sources.py     # Herbie wrappers, per-model search strings
    decode.py      # GRIB -> numpy via eccodes, unit conversion to spec units
    regrid.py      # to the spec grid for each model
    deaccum.py     # model running totals -> clamped step-to-step periods
                   #   (run.Deriver sums them back into the spec's accum totals)
    writer.py      # Float16 + raw DEFLATE, manifest (atomic, written last)
    store.py       # LocalStore (folder) / S3Store (B2): put/get/remove_run, no list/HEAD
    run.py         # CLI entry point (one model, one or more runs)
    cron.py        # scheduled job: all models, time budget, resume, stale-data exit code
    verify.py      # independent spec-level checker + debug PNGs
  tools/           # one-off generators for spec/fixtures/ (output is checked in)
  tests/
```

## Rules
- Always resolve "latest run" to a run that actually exists on the source; models
  publish forecast hours over ~1–2 h. Mark `complete: false` until all steps exist.
- HRRR: only 00/06/12/18z runs go to 48 h; use those cycles for trends.
- Spec v3 `accum` fields (apcp, snow10) = totals since init, built as a float64 running
  sum of clamped periods (period = model_total[t] − model_total[t−1], tiny negatives → 0),
  so stored totals never decrease; `verify` checks that. No file at f000 (it's 0).
  Note GFS buckets reset every 6 h in some products — check and test this.
- Units: convert at decode time to spec units (K→°C, m→dam, kg/m² = mm).
- Raw DEFLATE: `zlib.compressobj(level=9, wbits=-15)`. Never plain `zlib.compress`.
- Tests must decode `../spec/fixtures/` and match expected values.
- Don't commit downloaded GRIB except tiny fixtures; cache downloads under `~/.cache/herbie`.
  Always pass `save_dir` to Herbie: its default is `~/data`.
- ECMWF: pin `resolution="0p25"`. Herbie defaults to 0.1° for runs after 2026-10-20.
- Identify GRIB messages by GRIB keys (shortName/level/stepType/start/end), not .idx
  text: GFS labels running totals "0-120 hour acc" or "0-5 day acc", and f001–f006
  carry the bucket and the total as two identical messages.
