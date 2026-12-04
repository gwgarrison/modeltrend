# Data format spec — `format_version: 3`

The contract between `pipeline/` (producer) and `ios/` (consumer).
Change it only per the rule in the root `CLAUDE.md`.

**Changes in v3** (from v2): path prefix `v3/`; `apcp` and `snow10` are now
**accumulated from the run's init time** (field kind `accum`, replacing
`period`), so any window total is the difference of at most two files (§5);
`period_hours` is removed from the manifest (§6); accum totals never decrease
from step to step (§5); precision note for differences of totals (§2); fixtures
moved to `v3/` with a window check (§8).

**Changes in v2** (from v1): path prefix `v2/`; file-presence rule (§1) —
period fields have no file at the first step; `period_hours` lives per run
(§4/§6 wording fixed); `gust` is not provided by ecmwf; per-model `snow10`
methods (§4); forecast length capped at f168 (§5); Float16 precision note (§2);
concrete fixtures (§8).

## 1. Storage layout

All paths are relative to a base URL (local folder in dev, CDN in prod).

```
v3/manifest.json
v3/{model}/{run}/{field}/f{FFF}.bin
```

- `model`: `gfs` | `ecmwf` | `hrrr`
- `run`: init time UTC as `YYYYMMDDHH` (e.g. `2026120112`)
- `field`: field id from §4
- `FFF`: forecast hour, zero-padded to 3 digits (`f006`, `f048`, `f120`)

**File presence.** For every step listed in a run's `steps` (§6):
- every **instant** field the model provides has a file;
- every **accum** field the model provides has a file for every step
  **except `steps[0]`**. Its value at `steps[0]` (= f000) is **0 everywhere the
  model has data** by definition; consumers use 0 without fetching anything.

Files are immutable once written. The manifest is written **last**, atomically
(write to temp key, then replace), so the app never sees a half-published run.
CDN cache: grids long-lived; `manifest.json` max-age ≈ 60 s.

## 2. Grid file (`.bin`)

- Payload: values as **IEEE 754 half-precision (Float16), little-endian**.
- Order: row-major, **north → south** rows, **west → east** columns
  (row 0 = northernmost latitude, `lat_max`).
- Missing / outside-domain: `NaN`.
- Compression: **raw DEFLATE (RFC 1951), no zlib/gzip header**.
  - Python: `zlib.compressobj(level=9, wbits=-15)`
  - Swift: Apple `Compression` framework `COMPRESSION_ZLIB` (which is raw DEFLATE).
  - Gotcha: plain `zlib.compress()` adds a header that Apple's decoder rejects.
- No in-file header; dimensions come from the manifest grid definition.
- Decompressed size must equal `nx * ny * 2` bytes; consumers must check this.
- Precision: Float16 has ~3 significant digits. E.g. `z500` (≈ 500–600 dam) is
  stored in 0.5 dam steps, so run-to-run `z500` differences under ~1 dam are noise.
- Accum totals: Float16 spacing is 0.0625 mm at 64–128 mm, 0.25 mm at 256–512 mm
  and 0.5 mm above 512 mm. A window total (difference of two totals, §5) can
  therefore be off by up to one spacing of the larger total (≈ 0.01″ in very wet
  places). Consumers clamp differences to ≥ 0.

## 3. Grids

Each model has its own regular lat-lon grid (difference maps are always
within one model, so grids need not match across models). Defined in the manifest:

| model | resolution | lon range | lat range | nx × ny |
|-------|-----------|-----------|-----------|---------|
| gfs   | 0.25°     | −126 → −66 | 22 → 51 | 241 × 117 |
| ecmwf | 0.25°     | −126 → −66 | 22 → 51 | 241 × 117 |
| hrrr  | 0.05° (regridded from native 3 km Lambert, bilinear) | −126 → −66 | 22 → 51 | 1201 × 581 |

Grid points are cell centers; `lon[i] = lon_min + i*dlon`, `lat[j] = lat_max − j*dlat`.

## 4. Fields

Canonical units are what is stored; the app converts for display (°F, inches, mph).
The manifest's `fields` lists each field's `units`, `kind` (`instant` | `accum`)
and the `models` that provide it.

| field id | meaning | units | kind | models | notes |
|----------|---------|-------|------|--------|-------|
| `apcp`   | precipitation **accumulated from init to this step** | mm | accum | gfs, ecmwf, hrrr | see §5 |
| `snow10` | snowfall accumulated from init to this step, 10:1 ratio | cm | accum | gfs, ecmwf, hrrr | label "10:1" in UI; method below |
| `t2m`    | 2 m temperature | °C | instant | gfs, ecmwf, hrrr | |
| `refc`   | simulated composite reflectivity | dBZ | instant | gfs, hrrr | not available for ecmwf |
| `z500`   | 500 mb geopotential height | dam | instant | gfs, ecmwf, hrrr | |
| `gust`   | surface wind gust (instantaneous) | m/s | instant | gfs, hrrr | ecmwf open data only has period-max gust; omitted |

`snow10` methods (all at 10:1, so cm of snow = mm of liquid equivalent). The
pipeline computes a snow amount for each step-to-step period, then stores the
running sum (§5):
- **gfs**: period precip × period-mean categorical-snow fraction (de-averaged
  from GFS's CSNOW bucket averages).
- **hrrr**: period precip × mean of instantaneous categorical snow at the
  period's start and end.
- **ecmwf**: the model's own snowfall water equivalent (`sf`) for the period × 10.

## 5. Accumulated fields — IMPORTANT

Models publish precip accumulated **from their own init time**. Comparing
"total precip through Sat 18z" between a 00z and a 06z run would wrongly include
00–06z rain in only one of them.

The pipeline stores, for each step, the total **from that run's init** (`accum`
kind; 0 at `steps[0]`). The app computes the total over a user window
`[window_start, valid_time]` for each run as

    total = acc[valid_time − init] − acc[window_start − init]      (acc[0] = 0)

then clamps it to ≥ 0. `window_start` defaults to the init time of the **newest**
run being compared, and every run in a comparison uses the **same** window. A run
can be compared only if its init is no later than `window_start` and both
`window_start − init` and `valid_time − init` are in its `steps`.

**Totals never decrease.** The pipeline de-accumulates the model's fields into
step-to-step periods, clamps tiny negatives to 0, sums them in float64 and only
then rounds to Float16. Rounding is monotone, so for every grid point and every
pair of steps `a < b`, `acc[b] ≥ acc[a]` (or both are NaN).

Steps (exact values come from the manifest per run):

| model | cycles used | steps |
|-------|-------------|-------|
| gfs   | 00/06/12/18z | hourly f000–f120, then 3-hourly to f168 |
| ecmwf | 00/12z | 3-hourly f000–f144, then 6-hourly to f168 |
| ecmwf | 06/18z | 3-hourly f000–f144 |
| hrrr  | 00/06/12/18z only | hourly f000–f048 |

## 6. `manifest.json`

```json
{
  "format_version": 3,
  "generated_at": "2026-12-01T18:42:10Z",
  "grids": {
    "gfs":   {"lon_min": -126.0, "lat_max": 51.0, "dlon": 0.25, "dlat": 0.25, "nx": 241, "ny": 117},
    "ecmwf": {"lon_min": -126.0, "lat_max": 51.0, "dlon": 0.25, "dlat": 0.25, "nx": 241, "ny": 117},
    "hrrr":  {"lon_min": -126.0, "lat_max": 51.0, "dlon": 0.05, "dlat": 0.05, "nx": 1201, "ny": 581}
  },
  "fields": {
    "apcp": {"units": "mm",  "kind": "accum",   "models": ["gfs", "ecmwf", "hrrr"]},
    "refc": {"units": "dBZ", "kind": "instant", "models": ["gfs", "hrrr"]}
  },
  "models": {
    "gfs": {
      "runs": [
        {
          "run": "2026120112",
          "complete": true,
          "steps": [0, 1, 2, 3]
        }
      ]
    }
  }
}
```

- `runs` sorted newest first; max 6 kept per model.
- `steps` is always contiguous from `0` in the model's step sequence (§5).
- `complete: false` runs may be shown as "arriving…" with only the steps listed.

## 7. Retention

Pipeline deletes grids for runs that fell out of the manifest, **after**
publishing the new manifest.

## 8. Fixtures

`spec/fixtures/` holds data both test suites decode and check against the same
numbers:

- `v3/manifest.json` — model `gfs` on a **10 × 8** grid
  (`lon_min −100, lat_max 40, dlon = dlat = 1`), one run `2026120100`,
  steps `[0, 1, 3]`, fields `t2m` (instant) and `apcp` (accum).
  Consumers must take dimensions from the manifest's `grids`, never from a hard-coded table.
- `v3/gfs/2026120100/t2m/f000.bin`, `f001.bin`, `f003.bin` and
  `v3/gfs/2026120100/apcp/f001.bin`, `f003.bin` (no `apcp/f000.bin`, per §1).
- `expected.json`:
  - `files` — for each `.bin`: decompressed byte count, the full array of values
    as decoded Float16 (`null` = NaN), and a few spot checks `{"row", "col", "value"}`.
    Includes a NaN, negative values, and values that round under Float16.
  - `windows` — window totals per §5, computed in float32 from the decoded
    Float16 values and clamped to ≥ 0: `apcp` over `[f000, f003]` and over
    `[f001, f003]`, as full arrays plus spot checks.
- `grib/` — tiny GRIB2 messages (a few KB, cropped from real model output)
  used only by the pipeline's decode tests.
