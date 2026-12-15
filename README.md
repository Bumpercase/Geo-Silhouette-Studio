# Geo-Silhouette Studio V3.0.2

Windows tile-cache hotfix release. This repository contains the Studio wrapper and its guarded patcher; the upstream rendering engine is downloaded separately during setup.

Patch compatibility hotfix: the V3 engine patcher now matches the current upstream `tile_bank.py` and `main.py` even when harmless blank lines differ. Existing users can replace `patch_engine.py` and run `FIX_PATCHER.bat` without reinstalling Python packages.

A local browser control panel for the original `minsdevv/geo-silhouette` rendering engine. The Studio interface is not a replacement for the upstream satellite matcher: it manages source videos, engine settings, projects, presets, render monitoring and exports on the local PC.

Original concept by MinsDev https://github.com/minsdevv ● https://github.com/minsdevv/geo-silhouette


## Requirements

- Windows 10/11, 64-bit
- Python 3.11 (64-bit) and Git for Windows
- FFmpeg on PATH for MP4 exports (FFprobe is recommended but optional; FFmpeg is used to detect silent videos when FFprobe is unavailable)
- Internet access during setup and when the engine downloads country data and satellite imagery
- Adequate free disk space for the tile bank, cached imagery, video and retained PNG frames

## Install

1. Install Python 3.11 64-bit from <https://www.python.org/downloads/windows/>.
2. Install Git for Windows from <https://git-scm.com/download/win>.
3. Install FFmpeg and add its `bin` directory to PATH.
4. Extract this folder to a writable location such as `C:\GeoSilhouetteStudio`.
5. Run `SETUP.bat`. It creates `.venv`, installs Studio and engine dependencies, clones the upstream project, applies the V3 source patches, and validates patched Python syntax.
6. Run `START.bat`. The local browser interface opens at <http://127.0.0.1:8765>.

The setup script deliberately uses multiline error handling. It does not silently continue when Python, Git, pip, the upstream clone or V3 patching fails. Its console remains open on failure.

## V3.0.2 features

### Studio client

- Redesigned desktop workspace: large source/output preview on the left, geographic and rendering controls on the right.
- Video upload by file picker or drag-and-drop; source video preview in the browser.
- Clickable world country map using Natural Earth country boundaries (downloaded and cached by the browser on first use).
- Select up to four countries for combined tile matching; the limit avoids unbounded descriptor-bank memory use.
- Three normal grid densities: 4×4, 8×8 and 16×16.
- Adaptive quadtree maximum densities: 4×4, 8×8 and 16×16; detail regions subdivide, flatter regions remain larger.
- Fast Preview, Balanced, High Quality and Ultra Detail starting profiles, plus saved custom presets.
- Otsu, adaptive threshold, edge and background-difference silhouette extraction.
- Start frame, sampled-frame count, still-image preview, title, edge weighting, separate source-sampling FPS and output FPS controls.
- H.264/H.265 encoding options, CRF quality, encoder preset, audio bitrate, adjustable soundtrack sync offset (±5 seconds) and no-audio export.
- Project save/load, settings persistence, render history, live console, progress, throughput, ETA, a sequential render queue (up to 10 waiting jobs), cooperative pause/resume between frames, and a downloadable diagnostics report.
- Comparison mode for side-by-side playback of two completed MP4 renders with synchronized seeking/playback.
- Cache status and cache clearing for the upstream engine's local imagery/country-data cache; clearing it makes future runs download or rebuild data again.
- Re-encode an existing MP4 with different H.264/H.265 settings without running the satellite matcher again.
- Rebuild an MP4 from retained PNG frames after a failed FFmpeg mux, including the saved audio track when available.

### Engine patches

`patch_engine.py` applies guarded modifications to the upstream repository after it is cloned:

- Replaces the fragile journey-history JSON write with validation, `.bak` backups, atomic writes, corrupt-file preservation and safe reset/recovery.
- Extends normal uniform grid choices to 4×4, 8×8 and 16×16.
- Extends adaptive quadtree depth to 4×4, 8×8 and 16×16. This uses the upstream matcher's existing quadtree subdivision logic.
- Adds a combined descriptor bank for up to four selected countries. Tile imagery harmonization uses the country associated with each matched tile.
- Adds export settings for H.264/H.265, CRF, FFmpeg preset, audio bitrate, independent source sampling FPS and output-FPS conversion.
- Uses the source audio stream unchanged when it can be copied into the extraction container; otherwise it falls back to one AAC encode at the selected bitrate. The final mux copies that extracted stream instead of re-encoding it again. Silent videos are supported even when FFprobe is unavailable; the engine recognises FFmpeg's no-audio extraction response and continues without an audio track.
- Keeps rendered frame PNGs in the job directory. If MP4 muxing fails, completed frames are retained and copied into a downloadable ZIP archive containing the PNG frames, job metadata and extracted audio when present; the Studio can rebuild an MP4 from that archive without the original job folder or another satellite-matching pass.
- Adds cooperative pause/resume at frame boundaries; an in-progress satellite tile request is allowed to finish before pausing.
- Adds a sequential render queue. Each queued job snapshots its source video and settings so replacing the upload does not change the queued input; up to ten jobs may wait.
- Applies patches in a staging copy, checks Python syntax, then atomically replaces engine files. A failed patch leaves the live upstream files untouched.

The patcher checks the upstream source patterns before editing and runs Python syntax validation after patching. If upstream code changes incompatibly, patching stops with an error rather than guessing at modified source code. Original engine files are saved with `.pre-v3` suffixes before being patched.

## Use

1. Upload a video.
2. Select one or more countries by clicking the world map, or enter a country name / ISO-3 code. Up to four country banks can be combined.
3. Choose Grid or Adaptive mode. Normal mode offers 4×4, 8×8 and 16×16 uniform grids. Adaptive mode offers 4×4, 8×8 and 16×16 maximum subdivision.
4. Choose silhouette extraction and a performance profile. The performance profile controls native CPU thread limits; it does not promise a fixed speed increase.
5. Set the starting source frame and number of frames. Use Single-frame preview for a quick matching test.
6. Choose the output codec and quality. Source audio is preserved by default; the No Audio option disables it. Adjust Audio Sync Offset in milliseconds when the soundtrack needs a small timing correction (positive delays it; negative advances it).
7. Start rendering, or use Queue to add another job while one is running. Queued jobs run sequentially and keep the source video that was selected when queued. Use Pause to pause after the current frame finishes, or Cancel to stop the active job. Frames are retained, even if encoding fails. Use Re-encode to change the settings of an existing MP4, or Rebuild MP4 directly from a retained frame ZIP when the original mux failed; the archive carries its timing metadata and extracted audio where available. Download a diagnostics report from the engine console if troubleshooting is needed.

## Storage layout

- `work/input/` — uploaded source video
- `work/output/` — final media, silhouette previews and downloadable frame ZIP archives
- `work/output/job_*/` — per-job working directory, including retained individual PNG frames
- `work/projects/` — saved projects
- `work/presets/` — saved rendering presets
- Upstream imagery/tile caches remain in `geo-silhouette/cache`; the Studio reports cache size and can clear it when no render is active.

## Limitations and notes

- Multiple selected countries are combined at the tile-descriptor level. The upstream output layout's small country mini-map still uses the primary selected country; the actual matched tile sources can come from any selected country.
- The map's country outlines need internet access on the first load. If the map cannot load, ISO-3 entry remains available.
- The upstream engine uses its configured imagery provider(s) and licensing/availability restrictions. This Studio does not bypass provider terms or provide a guaranteed offline global imagery archive.
- Source sampling FPS is implemented by seeking source frame indices at the selected cadence. The default uses every source frame. For variable-frame-rate input, constant-rate frame indexing is an approximation; constant-frame-rate source videos provide the most predictable audio synchronisation.
- The existing upstream single-region mode remains limited to one VNM still frame. Use Grid mode for videos and other countries.
- CPU thread settings, cached tiles and the upstream engine's internal worker pools affect performance. Frames remain sequential because the upstream temporal-smoothing matcher reuses the previous frame's selections; tile/network work is threaded, but this release does not parallelise whole frames or provide GPU rendering / hardware video encoding.
- Adaptive subdivision is automatic from the upstream match and edge scores. User-drawn/manual detail zones are not included in this build.
- Output FPS conversion uses FFmpeg frame-rate conversion (frame duplication/drop as needed); experimental optical-flow interpolation is not included.
- Variable-frame-rate input timing is approximated from the source's reported average FPS. Constant-frame-rate sources provide the most predictable timing and audio sync.
- Imagery provider selection remains governed by the upstream engine configuration; this Studio does not yet expose a separate provider selector or imagery licensing override.
- This build binds only to `127.0.0.1`; do not expose the local server to a public network.

### Deliberately deferred advanced options

GPU/NVENC/QSV/AMF encoding, full frame-parallel rendering, manual adaptive-detail masks, experimental frame interpolation, VFR-exact timing, a provider selector, and custom output canvas dimensions are not implemented in this first V3 build. They need hardware/provider-specific validation rather than being exposed as controls that may not work on a given PC.

## Manual server start

```powershell
.\.venv\Scripts\Activate.ps1
python -m uvicorn server:app --host 127.0.0.1 --port 8765
```

Upstream project: <https://github.com/minsdevv/geo-silhouette>


## V3.0.2 Windows tile-cache hotfix

If a render reports `PermissionError: [WinError 5]` while replacing a file under `cache\esri_tiles`, close the Studio, replace `patch_engine.py` with the updated copy from this release, and run `FIX_TILE_CACHE.bat`. The patch serializes access to each tile cache path, retries transient Windows file locks, and lets the current render continue with the downloaded tile in memory if the cache file cannot be replaced. It does not delete the imagery cache or retained frame archives.
