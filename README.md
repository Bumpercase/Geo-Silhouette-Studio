# Geo-Silhouette Studio V5.0.0

**Turn video into satellite-imagery mosaics.** Geo-Silhouette Studio analyses frames from a source video, matches their silhouettes against geographic terrain patterns, and builds a video from satellite-image tiles.

V5.0.0 is the final V5 release. It bundles the rendering engine inside the application package and adds worldwide terrain mode, selectable video compositions, and four-direction tile rotation while retaining the Studio's persistent render workflow.

![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11-blue) ![Version](https://img.shields.io/badge/version-5.0.0-green) ![Python](https://img.shields.io/badge/Python-3.11-blue)

## Contents

- [Features](#features)
- [Video compositions](#video-compositions)
- [Terrain sources](#terrain-sources)
- [Requirements](#requirements)
- [Installation](#installation)
- [First render](#first-render)
- [Keyboard shortcuts](#keyboard-shortcuts)
- [Project structure](#project-structure)
- [Troubleshooting](#troubleshooting)
- [External data and notices](#external-data-and-notices)

## Features

### Rendering engine

- Normal grids at 4×4, 8×8, and 16×16.
- Adaptive subdivision that allocates more detail to complex silhouette areas.
- Cardinal tile rotation at 0°, 90°, 180°, and 270°; optional fine 32-angle rotation.
- Worldwide tile-bank mode using a global land mask and spatially distributed tile sampling.
- Country-specific and multi-country tile sources.
- Otsu, adaptive-threshold, edge-based, and background-difference silhouette extraction.
- Temporal tile reuse and matching continuity where supported by the render mode.

### Studio workflow

- Browser-based local control room at `http://127.0.0.1:8765`.
- Detached rendering service: closing the browser does not cancel an active render.
- Persistent jobs, render queue, restart recovery, and retry support.
- Saved projects, custom presets, Render Library, side-by-side comparison, and retained frame archives.
- Render progress, throughput, ETA, CPU/RAM readings, engine console, and downloadable diagnostics.
- Dark and light themes.

### Export

- FFmpeg-based H.264 and H.265/HEVC export.
- Original source-audio extraction and muxing, optional no-audio export, and audio offset control.
- Configurable source sampling FPS, output FPS, CRF quality, encoder preset, and audio bitrate.
- Re-encode existing MP4 files and rebuild videos from retained frame archives.

## Video compositions

| Composition | Output size | Layout |
|---|---:|---|
| Horizontal | 1920 × 1080 | Large terrain grid on the left; source silhouette, match-difference preview, map, and six statistics on the right. |
| Vertical | 1080 × 1920 | Original portrait layout with the terrain grid, country map, and statistics. |

Both compositions include the **GEO SILHOUETTE BY BUMPERCASE** heading and **SATELLITE TERRAIN COMPOSITION** subheading by default. A custom video title can be entered in the render controls.

Horizontal map selection follows these rules:

| Selected terrain sources | Map in the rendered video |
|---:|---|
| 1 country | Selected country's map |
| 2 countries | Combined map of both selected countries |
| 3 or 4 countries | Green world map |
| Worldwide terrain | Green world map |

The terrain panel preserves its aspect ratio; tiles are not stretched to fill the canvas.

## Terrain sources

Choose one of the following source modes:

- **One country:** uses the selected country's geographic source and map.
- **Two countries:** combines both selected sources; horizontal output shows both country outlines in one fitted map.
- **Three or four countries:** the horizontal output uses the world map.
- **Worldwide terrain:** samples terrain descriptors across the global land mask. The global bank is deliberately bounded rather than indexing every XYZ tile at every zoom level; selected satellite imagery is fetched on demand.

Country-specific banks use detailed country boundary and land-cover data where available. Worldwide mode uses lower/mid zooms and geographically distributed samples to limit memory and cache size. Worldwide mode is intended for Grid rendering. The legacy single-region mode remains limited to its existing Vietnam still-frame workflow.

The worldwide index is not an exhaustive catalogue of every satellite image. Coverage, detail, and download availability depend on the geographic data and imagery providers.

## Requirements

1. **Windows 10/11, 64-bit.**
2. **Python 3.11, 64-bit**, with the Windows Python launcher (`py.exe`).
3. **FFmpeg**, with `ffmpeg.exe` and `ffprobe.exe` available on `PATH` for MP4 encoding and audio inspection.
4. Internet access for dependency installation, geographic boundary downloads, and satellite imagery.

Git for Windows is not required. The rendering engine source is included in this package.

## Installation

1. Download and extract the V5.0.0 package to a writable folder, for example `D:\Geo-Silhouette-Studio-V5`.
2. Install Python 3.11 64-bit and FFmpeg. Reopen Command Prompt after changing `PATH`.
3. Run **`SETUP.bat`**. It creates `.venv`, installs Studio and engine dependencies, and checks the bundled engine source. It does not clone or patch another repository.
4. Run **`CHECKS.bat`** to execute compilation and regression checks.
5. Run **`START.bat`**. The local Studio opens at `http://127.0.0.1:8765`.

The first installation can take several minutes because geospatial dependencies are substantial. The first render for a country or worldwide mode also needs to build/download geographic and tile caches.

## First render

1. Upload a source video (`.mp4`, `.mov`, `.mkv`, `.avi`, `.webm`, or `.m4v`).
2. Select one to four countries on the map, or enable **Use worldwide terrain**.
3. Select **Normal** or **Adaptive** grid mode and choose the grid density.
4. Select **4 directions** or **Fine rotation**.
5. Choose **Horizontal** or **Vertical** composition.
6. Set the frame range, source sampling FPS, output FPS, video codec, quality, and audio options.
7. Use **Single-frame preview** to check the composition, then run a short render before processing a longer clip.

Higher grid density, adaptive detail, additional source countries, and longer videos increase CPU time, memory use, download requirements, and disk usage.

## Keyboard shortcuts

| Shortcut | Action |
|---|---|
| `Ctrl + O` | Choose a source video |
| `Ctrl + Enter` | Start a render |
| `Ctrl + Shift + Space` | Pause or resume an active render |
| `Ctrl + Shift + S` | Save current render settings as a project |

For `Ctrl + Shift + S`, enter a project name in **Projects & Presets** first. The shortcut works even while the project-name field is focused.

## Project structure

| Path | Purpose |
|---|---|
| `server.py` | Local API, persistent jobs, queue, recovery, and file management. |
| `web/` | Browser interface and visual styling. |
| `engine/` | Bundled silhouette matching, tile-bank, renderer, geographic data, and audio/video modules. |
| `tests/` | Studio and V5 regression tests. |
| `work/input/` | Uploaded source videos. |
| `work/output/` | Job records, exported videos, previews, and retained frames. |
| `work/projects/` | Saved project settings. |
| `work/presets/` | Custom render presets. |
| `work/logs/` | Studio logs and diagnostic information. |
| `engine/cache/` | Geographic masks, tile-bank indexes, and satellite-image tiles. |
| `.venv/` | Python environment created by setup. |

Do not delete an active `work/output/job_*` folder. It is used for render monitoring, restart recovery, and retry. Clear cached geographic or satellite data only when necessary; those files may need to be downloaded or rebuilt on the next render.

## Troubleshooting

### Python 3.11 is not found

Install Python 3.11 64-bit and ensure `py.exe` is available. Check with `py -3.11 --version`, then run `SETUP.bat` again.

### MP4 export fails

Check that both `ffmpeg` and `ffprobe` are available on `PATH`. H.265 requires an FFmpeg build containing `libx265`; H.264 is the more compatible fallback.

### Satellite imagery downloads time out

Imagery and geographic datasets are provided by external services. Temporary outages, network timeouts, rate limits, or blocked domains may interrupt a render. Keep the local cache and retry when the provider is reachable.

### The Studio does not open or reconnect

Run `START.bat` and inspect `work/logs/server.log` and `work/logs/server-error.log`. The diagnostics report is available from the Studio or at `http://127.0.0.1:8765/api/diagnostics`. Keep the affected `work/output/job_*` folder when reporting a failed render.

## External data and notices

The Studio runs locally, but it requests geographic boundaries and satellite imagery from external providers. These services have their own terms, availability, and rate limits. Satellite imagery is not bundled with the application.

Third-party software and data notices are provided in [`UPSTREAM_NOTICE.md`](UPSTREAM_NOTICE.md). Review those notices before redistributing modified packages.
