# Changelog

## 5.0.0 — Final release

- Finalised the bundled V5 rendering engine; setup installs the engine directly without cloning or patching a second checkout.
- Added global terrain coverage using a Natural Earth land mask and a spatially distributed, memory-bounded tile index.
- Added four-direction tile rotation (0°, 90°, 180°, 270°) and retained optional fine 32-angle rotation.
- Added selectable horizontal 1920×1080 and vertical 1080×1920 video compositions.
- Horizontal maps now show the selected country for one-country renders, a combined map for two-country renders, and the green world map for worldwide or three-plus-country renders.
- Updated both video compositions with the GEO SILHOUETTE BY BUMPERCASE heading and the SATELLITE TERRAIN COMPOSITION subheading.
- Grouped navigation by workspace and render-settings columns, tracked each column independently, and placed System directly below Projects.
- Added Ctrl+O to choose a source video and Ctrl+Shift+S to save the current settings as a project.
- Retained persistent jobs, queue/recovery, safe file handling, frame archives, audio controls, FFmpeg export, presets, projects, Render Library, diagnostics, and the V4 Studio workflow.

## 4.0.0 — Previous Studio release

- Persistent render jobs, detached renderer service, queue recovery and restart reconnection.
- Safer settings, project, preset and job-record writes.
- Redesigned Studio workspace, render timeline, Job History, themes, diagnostics and comparison tools.
