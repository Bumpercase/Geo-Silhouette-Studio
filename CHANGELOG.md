# Changelog

## 4.0.0 — Final V4 package

- Replaced development-only in-memory queue handling with persisted job records and queue recovery.
- Runs the satellite renderer detached from the Studio server, with file-backed engine logs.
- Reconnects to a surviving renderer after a Studio server restart using PID, process start-time and command-line verification.
- Recovers a job saved during the short pending-to-queued transition instead of leaving it stranded in history.
- Validates orphaned renderer outputs after a server restart, so completed detached work is not mislabelled as interrupted when Windows no longer exposes its exit code.
- Preserves partial frames from interrupted renders and adds Retry actions for jobs with source snapshots.
- Added Job History API and UI.
- Added a navigation rail, three-column Studio workspace, frame timeline and light/dark theme.
- Added Ctrl+Enter render and Ctrl+Shift+Space pause/resume shortcuts.
- Added a local regression test suite and `CHECKS.bat`.
- Preserved V3.0.2 rendering options and upstream matching algorithm.

## 4.0.0-dev2 — Reliability preview

- Improved JSON writes and recovery, Windows cache handling and engine patching.
- Added browser reconnection and hidden background server launcher.
- Added diagnostics, saved frame recovery and API checks.
