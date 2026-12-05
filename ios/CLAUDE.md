# ios/ — Swift consumer app

Reads files exactly per `../spec/data-format.md`. That spec wins over anything here.

## Stack
- SwiftUI, MapKit, Swift 6 (strict concurrency), iOS 18+
- Local Swift package `ModelData` holds all non-UI logic so it can be tested with
  `swift test` (no simulator):
  - manifest decoding (Codable)
  - grid decoding: raw DEFLATE via Apple `Compression` (`COMPRESSION_ZLIB`) → `[Float16]`
  - window totals for accum fields: `acc[valid] − acc[window_start]`, clamped ≥ 0
    (spec v3 §5; at most 2 files per run) and run-to-run differences
  - point lookup (lat/lon → grid value) for the location headline
- Rendering (phase 4): `GridOverlayRenderer` (an `MKOverlayRenderer`) draws each MapKit
  tile on demand at screen resolution via `LayerRenderer`:
  - `MetalTileRenderer`: grids as `r32Float` textures (cached by grid id), one compute
    kernel per tile: pixel → lat/lon (exact Mercator) → nearest/bilinear sample → affine
    units (Change: `a·(v₁−v₂)`) → `ColorScale` stops. Shader source is an embedded string
    compiled at runtime with `mathMode = .safe` (keeps NaN checks).
  - `CPUTileRenderer`: the same math in Swift; fallback without Metal and the oracle for
    the GPU parity tests. Change the two together.
  - The overlay sits `.aboveRoads` (below map labels).

## Commands
```
cd ios/ModelData && swift test
cd ios && xcodegen generate            # after editing project.yml (never hand-edit .pbxproj)
xcodebuild -scheme ModelTrend -destination 'platform=iOS Simulator,id=<udid>' -derivedDataPath build build
# serve pipeline output for the app (from repo root):
python3 -m http.server 8000 --bind 0.0.0.0 -d pipeline/out
# screenshot helpers (launch args: see DevHooks.swift; Debug builds only):
xcrun simctl launch --terminate-running-process <udid> com.manicmutt.modeltrend -initialModel hrrr -initialField t2m -initialMode Change
xcrun simctl io <udid> screenshot shot.png
# device: app arguments go after `--`; --console shows the DEBUG per-tile render timings
xcrun devicectl device process launch --device <udid> --terminate-existing --console com.manicmutt.modeltrend -- -autoplay YES
```
TestFlight (Release archive → App Store Connect; build number must increase every upload):
```
BN=$(date +%Y%m%d%H%M)
xcodebuild -scheme ModelTrend -configuration Release -destination 'generic/platform=iOS' \
  -archivePath build/ModelTrend-$BN.xcarchive -allowProvisioningUpdates CURRENT_PROJECT_VERSION=$BN archive
xcodebuild -exportArchive -archivePath build/ModelTrend-$BN.xcarchive \
  -exportOptionsPlist Config/ExportOptions.plist -exportPath build/export -allowProvisioningUpdates
```
Version shown to users: `MARKETING_VERSION` in project.yml.

Dev launch arguments: `-initialModel`, `-initialField`, `-initialMode Change`, `-initialValidHours N`,
`-initialRegion lat,lon,span`, `-showGridCells YES`, `-skipLocation YES`, `-autoplay YES`,
`-renderer cpu` (force the CPU fallback).
`-dataSource dev`, `-showAbout YES`. All go through `DevHooks`, which reads nothing in Release builds
(TestFlight/App Store); the Advanced → Data source section is Debug-only too, so Release always uses
the cloud bucket. Release also sets `DEV_DATA_HOST = localhost` so the Mac's hostname isn't shipped.

App Store items: Advanced → About & data credits (`AboutView`: NOAA credit, ECMWF CC BY 4.0
attribution, licence link, disclaimer, modifications note; ECMWF is also credited in the headline
subtitle while ECMWF is shown). `SupportURL` / `PrivacyURL` in project.yml link from About once set.
Page drafts: `../docs/support.md`, `../docs/privacy.md`.
(Simulator names are ambiguous across runtimes; use `xcrun simctl list devices` and pass `id=`.)

## Project file
`project.yml` (XcodeGen) is the source of truth; `ModelTrend/` is an Xcode synced folder,
so new files are picked up without regenerating. Avoid hand-editing `.pbxproj`.
`Info.plist` lives in `Config/` (outside the synced folder, or Xcode copies it as a resource).
`Local.xcconfig` (gitignored; template `Local.xcconfig.example`) holds `DEVELOPMENT_TEAM`
and `DEV_DATA_HOST` (the Mac's `<LocalHostName>.local`, used by a phone to reach the dev server).

## Data source
- Base URL is configurable (`DataSource.baseURL`): dev = local folder or
  `python -m http.server` on the Mac; prod = CDN.
- Poll `manifest.json` (short cache); grid files are immutable → cache on disk by path.
  Caches from older spec layouts (`<host>/v2/`) are deleted at launch.
- Default: the cloud bucket, `ProdDataBaseURL` in project.yml (empty → Mac dev server).
  Mac dev server: simulator `http://localhost:8000/`, device `http://$(DEV_DATA_HOST):8000/`
  (plain HTTP only for local hosts via `NSAllowsLocalNetworking`). Switch under Advanced →
  Data source, or launch with `-dataSource dev` (screenshots on local data).
- Manifest refresh: on becoming active and every 5 min (at most once a minute); selections
  are kept by valid *date*; cached runs no longer in the manifest are pruned. Disk cache:
  `Caches/ModelData/<host>/<url path>/v3/...`.

## UI model
- Primary controls: **valid time** slider and **run** slider. Trend loop = playing the run slider.
- Toggle: Forecast ↔ Change (difference vs. previous run or vs. a chosen run).
- Location headline card at top. Model/field pickers kept simple; "Advanced" reveals the rest.
- Display units: °F, inches, mph by default (convert from spec units).

## Rules
- `ModelData` tests must decode `../spec/fixtures/` and match the same expected values as the Python tests.
- Never block the main actor on decoding; decode off-main and cache.
