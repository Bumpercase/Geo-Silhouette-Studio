# Geo-Silhouette Studio V4.0.0

**Turn video into satellite-imagery mosaics.** Geo-Silhouette Studio is a Windows desktop application with a browser-based control room and a local Python rendering engine. It analyses frames from a source video, matches their silhouettes to geographic tile patterns, and composes the result from real satellite imagery.

V4 focuses on a more dependable rendering workflow: persistent jobs, a detached render service, restart recovery, safer file handling, and a redesigned Studio interface. The upstream matching algorithm is retained for this release.

> **Platform:** Windows 10/11, 64-bit  
> **Release:** 4.0.0  
> **Interface:** Runs locally at `http://127.0.0.1:8765`

## Contents

- [Highlights](#highlights)
- [Grid and rendering modes](#grid-and-rendering-modes)
- [Requirements](#requirements)
- [Installation](#installation)
- [First render](#first-render)
- [Render jobs and background operation](#render-jobs-and-background-operation)
- [Files, cache, and data](#files-cache-and-data)
- [Troubleshooting](#troubleshooting)
- [Checks and diagnostics](#checks-and-diagnostics)
- [Architecture and upstream project](#architecture-and-upstream-project)
- [Licensing note](#licensing-note)

## Highlights

### Studio workspace

- Three-column workspace with navigation, source/output preview, render monitor, and settings.
- Dark and light themes.
- Render timeline, progress, throughput, estimated remaining time, CPU/RAM readings, and engine console.
- Job History, saved projects, custom presets, and a local Render Library.
- Side-by-side video comparison with synchronised playback.

### Persistent rendering

- The local Studio service runs independently of the browser tab and launcher window.
- The rendering engine runs as a separate process; closing the browser does not cancel a render.
- Job settings, source snapshots, process details, queue entries, and progress records are saved to disk.
- On restart, V4 attempts to reconnect to a surviving renderer and restore queued jobs.
- Completed or partial frame output is checked and retained where possible. Recoverable jobs can be retried from Job History.
- One render runs at a time, with up to ten additional jobs waiting in the queue.

### Safer file handling

- Settings, projects, presets, and job records use temporary-file writes and atomic replacement.
- Valid JSON backups are maintained and used to recover damaged primary files when possible.
- Windows file-lock and sharing errors receive bounded retries.
- The engine patcher validates staged changes, keeps pre-patch copies, and rolls back an unsuccessful patch operation.
- Satellite tile downloads use retry and cache-protection logic; rendering can continue with an in-memory tile if the cache cannot be written.

### Geography and export

- Select up to four tile-source countries using the map or ISO-3 country codes.
- H.264 or H.265/HEVC video export through FFmpeg.
- Audio extraction, configurable audio offset, output frame rate, and encoding quality controls.
- Render Library actions for previewing, downloading, comparing, re-encoding, and rebuilding video from retained frame archives.

## Grid and rendering modes

**Normal grid** uses uniform blocks across the image:

| Density | Layout | Use |
|---|---:|---|
| Low | 4 × 4 | Faster, broader shapes |
| Medium | 8 × 8 | More shape detail |
| High | 16 × 16 | Finer uniform detail |

**Adaptive grid** subdivides detailed silhouette areas while leaving flatter regions in larger blocks. Its maximum density can be set to 4 × 4, 8 × 8, or 16 × 16. The matching algorithm itself is retained from the upstream engine in V4.0.0.

Other controls include:

- Otsu, adaptive-threshold, edge-based, and background-difference silhouette extraction.
- Fast, Balanced, and Quality performance profiles.
- Single-frame preview, start frame, frame count, source sampling FPS, and output FPS.
- Video title, H.264/H.265 codec, CRF quality, encoder preset, audio bitrate, and audio synchronisation offset.

The upstream **Single region** mode is limited to one VNM still frame. Use **Grid** mode for video renders and other tile-source countries. Availability of geographic data and satellite imagery depends on the upstream providers.

## Requirements

Install these before running setup:

1. **Python 3.11, 64-bit** — the setup script uses the Windows `py` launcher and specifically checks for Python 3.11.
2. **Git for Windows** — used to download the pinned upstream engine revision.
3. **FFmpeg** — required for MP4 encoding and re-encoding. Add its `bin` directory to `PATH`.
4. **ffprobe** — recommended for source-video and audio-stream inspection; it is normally distributed with FFmpeg.
5. An internet connection — required during setup and when the engine needs to fetch geographic or satellite data.

Node.js is optional. `CHECKS.bat` uses it for an additional JavaScript syntax check when it is installed.

## Installation

1. Download and extract the V4 package to a normal writable folder, for example `D:\Geo-Silhouette-Studio-V4`.
2. Do not extract it over V3.0.2 or another development folder.
3. Install the requirements listed above. Reopen Command Prompt after changing `PATH` so the updated environment is available.
4. Run **`SETUP.bat`**. It creates the local `.venv`, installs the Studio and engine dependencies, downloads the tested engine revision, and applies the V4 compatibility patches.
5. When setup completes, run **`CHECKS.bat`** to run the local regression tests.
6. Run **`START.bat`**. The Studio opens in your default browser at `http://127.0.0.1:8765`.

The first setup may take several minutes because the Python and geospatial dependencies are substantial. The first render for a country may also take longer while geographic data and satellite tiles are downloaded or built into the local cache.

## First render

1. Open the Studio with `START.bat`.
2. Choose one or more tile-source countries on the map, or enter a country name or ISO-3 code.
3. Upload a supported video file: `.mp4`, `.mov`, `.mkv`, `.avi`, `.webm`, or `.m4v`.
4. Choose Grid mode, Normal or Adaptive grid behaviour, and a density.
5. For a quick check, enable **Single-frame preview**. For a video, set the start frame and frame count.
6. Review audio and export settings, then select **Start render**.
7. Find the result in the Render Library and in the local `work\output` folder.

For the first run, a short clip is recommended. Higher grid density, more selected countries, larger frame counts, and Quality mode can use substantially more time, memory, and disk space.

## Render jobs and background operation

V4 separates the browser interface, Studio service, and rendering engine:

- Closing the browser tab does **not** stop a render. Reopen `START.bat` or visit `http://127.0.0.1:8765` to reconnect to the Studio.
- Closing the `START.bat` console does **not** stop the hidden Studio service.
- **`STOP.bat` stops the Studio service only.** An already detached render is designed to continue; start the Studio again to reconnect.
- Use **Cancel render** in the Studio when you actually want to terminate the active render.
- A Windows shutdown, power loss, or forced termination of the renderer can interrupt a job. V4 attempts to preserve completed frames and mark the job appropriately. Retry is available when the required source snapshot remains available.

Keyboard shortcuts:

| Shortcut | Action |
|---|---|
| `Ctrl` + `Enter` | Start a render |
| `Ctrl` + `Shift` + `Space` | Pause or resume an active render |

The service listens on `127.0.0.1` only. It is designed for use on the same PC; do not expose the port through router port-forwarding or a public reverse proxy.

## Files, cache, and data

The application creates its working folders alongside the installation:

| Path | Purpose |
|---|---|
| `work\input\` | Uploaded source videos |
| `work\output\` | Job records, rendered files, previews, and retained frames |
| `work\projects\` | Saved project settings |
| `work\presets\` | User-created render presets |
| `work\logs\` | Studio service output and error logs |
| `geo-silhouette\` | Pinned upstream engine, patched locally by V4 |
| `.venv\` | Python environment created by setup |

Do not delete a `work\output\job_*` folder while its job is running. Job records and source snapshots in those folders are used for monitoring, restart recovery, and retry. Render archives and retained PNG frames can consume substantial disk space; remove old jobs only after confirming that you no longer need them.

The Studio service and rendering engine run locally. The source video is processed by the local engine. However, the application does contact external services for the upstream engine download, geographic datasets, country outlines, and satellite imagery. Those providers may receive data requests and apply their own availability, terms, and rate limits. The Studio does not bundle the satellite imagery.

## Troubleshooting

### `SETUP.bat` says Python was not found

Install Python 3.11 **64-bit** and ensure the Windows Python launcher (`py.exe`) is available. Open a new terminal and check `py -3.11 --version` before running setup again.

### Git is not found

Install Git for Windows, ensure `git` is on `PATH`, reopen the terminal, and run `SETUP.bat` again.

### MP4 export fails or FFmpeg is missing

Install an FFmpeg build that includes the requested encoder, add its `bin` folder to `PATH`, and reopen the Studio. H.265 requires an FFmpeg build with the `libx265` encoder. `ffprobe` is recommended for checking source audio streams.

### The Studio does not open

Run `START.bat` again and review `work\logs\server.log` and `work\logs\server-error.log`. If port `8765` is occupied by another application, close that application or resolve the port conflict before starting V4.

### A render is interrupted or does not reconnect

Reopen the Studio with `START.bat`, then inspect Job History. Download diagnostics from the Studio's **Diagnostics** link or open `http://127.0.0.1:8765/api/diagnostics`. Keep the affected `work\output\job_*` directory and logs when reporting the problem.

### Satellite data downloads are slow or time out

Check the internet connection and try again later. The engine uses external geographic and imagery providers; temporary outages, rate limits, or large first-time downloads can affect render startup. Keep the local cache unless you specifically need to rebuild it.

## Checks and diagnostics

Run **`CHECKS.bat`** after setup or after changing files. It performs:

- Python compilation checks for the Studio and patched engine files.
- The seven runtime regression tests included in `tests\test_runtime.py`.
- A JavaScript syntax check when Node.js is installed.

The Studio provides a downloadable diagnostics report at `http://127.0.0.1:8765/api/diagnostics`. Include that report and the relevant files from `work\logs\` when reporting a problem. Remove personal filenames or other information you do not want to share before posting logs publicly.

## Architecture and upstream project

The V4 package contains the local FastAPI service, browser interface, Windows launch scripts, patcher, and regression tests. During setup it downloads the upstream rendering engine at a pinned commit so that the patcher works against a known source revision:

- Upstream engine: [minsdevv/geo-silhouette](https://github.com/minsdevv/geo-silhouette)
- Pinned revision: [`e804e8c`](https://github.com/minsdevv/geo-silhouette/commit/e804e8ccd818c550f9bd10135b93b58721044188)

The upstream engine performs silhouette extraction, matching, geographic tile selection, and image composition. The V4 Studio manages the local workflow, job lifecycle, recovery, and interface. The browser map uses Natural Earth-derived country outlines; satellite imagery and other geographic data are fetched from the providers configured by the upstream engine.

## Licensing note

The V4 archive does not currently include a `LICENSE` file for the Studio wrapper. The upstream engine's licence does not automatically determine the licence of this Studio code. Add the intended project licence before inviting external contributions or granting permission to reuse or redistribute the wrapper. Third-party geographic and imagery providers have separate terms.
