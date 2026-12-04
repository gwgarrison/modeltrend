# Project brief (working name: "modeltrend")

An iPhone app that shows weather model maps (like weather.us / Pivotal) but is
**simpler**, and centered on one idea: **how the forecast is changing from run
to run** (dProg/dt). Users pick a *valid time* ("Saturday 6pm") and see what each
recent model run predicted for that moment, how it shifted, and by how much.

Built by one indie developer (ManicMutt). Python server pipeline + Swift iOS app.

## Core features (MVP)
1. **Trend loop** – animate the last 4–6 runs of one model, all valid at the same time.
2. **Difference map** – latest run minus a previous run, diverging red/blue shading.
3. **Location headline** – one plain sentence for the user's location,
   e.g. "Snow through Sat 6pm: 8″ → 5″ → 3″ over the last three GFS runs."

## MVP scope (do not expand without asking)
- Models: GFS, ECMWF open data (IFS 0.25°), HRRR.
- Domain: CONUS only.
- Fields: see `spec/data-format.md` (≈6 fields).
- History: last 6 runs per model (HRRR: last 6 synoptic cycles 00/06/12/18z).
- No accounts, no push notifications, no Android, no web in v1.

## Product principles
- Location- and question-first. Model jargon lives behind an "Advanced" toggle.
- Fewer, better maps. Every map must earn its place.
- Always compare **the same valid time** across runs. Never compare forecast hour to forecast hour.
- Label methods honestly (e.g. "Snow, 10:1 ratio").

## Repo layout
```
CLAUDE.md            ← this file
spec/data-format.md  ← THE contract between server and app (source of truth)
pipeline/            ← Python: download, decode, regrid, write grids + manifest
ios/                 ← Xcode project + local Swift package `ModelData`
```

## The contract rule
`spec/data-format.md` is the single source of truth for everything that crosses
the server/app boundary. Any change to it must:
1. bump `format_version`,
2. be applied to **both** `pipeline/` and `ios/` in the same change,
3. update the shared test fixtures in `spec/fixtures/`.

## Build phases
1. **Prototype** – `pipeline/prototype/gfs_trend.py`: last 4 GFS runs of total
   precip, one valid time, save individual + difference PNGs. Eyeball it.
2. **Pipeline (local)** – writes spec-format grids + `manifest.json` to `./out/`.
   Tests use tiny GRIB fixtures checked into the repo.
3. **iOS against local data** – app reads sample output bundled or served from a
   local folder/`python -m http.server`. Full UI before any cloud exists.
4. **Rendering** – CGImage overlay first (fallback), then Metal shader that colors
   raw grids on the GPU (forecast + difference modes, custom color scales).
5. **Deploy** – scheduled pipeline job (GitHub Actions, `.github/workflows/pipeline.yml`)
   → Backblaze B2 (S3-compatible, free tier); CDN with a domain before public release.

## Working agreements for Claude Code
- Use plan mode for anything touching the spec, the regridding, accumulated
  fields, or the Metal renderer.
- Prefer small, verifiable steps; produce images/screenshots that can be checked by eye.
- Never commit downloaded GRIB files except the tiny fixtures in `spec/fixtures/`.
- Keep secrets (B2/S3 keys) in env vars / GitHub secrets, never in the repo.
- B2 free tier caps downloads (2,500/day, shared by the pipeline and all phones): the pipeline
  must not list or HEAD the bucket; its only reads are the manifest and resume totals.
