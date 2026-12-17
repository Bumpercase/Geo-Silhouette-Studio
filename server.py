from __future__ import annotations

import json
import time as _time
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator, model_validator

try:
    import psutil
except ImportError:  # resource gauges are optional if psutil is unavailable
    psutil = None

VERSION = "5.0.0"
ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
WORK = ROOT / "work"
INPUT = WORK / "input"
OUTPUT = WORK / "output"
PROJECTS = WORK / "projects"
PRESETS = WORK / "presets"
ENGINE = ROOT / "engine"
SETTINGS_FILE = WORK / "studio_settings.json"
for folder in (INPUT, OUTPUT, PROJECTS, PRESETS):
    folder.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="Geo-Silhouette Studio", version=VERSION)
app.mount("/web", StaticFiles(directory=WEB), name="web")
lock = threading.RLock()
process: Optional[subprocess.Popen[str]] = None
current_pause_file: Optional[Path] = None
render_queue: list[dict[str, Any]] = []

state: dict[str, Any] = {
    "running": False, "status": "idle", "stage": "idle", "message": "Ready",
    "logs": [], "started": None, "finished": None, "outputs": [],
    "command": [], "return_code": None, "progress": 0, "frames_done": 0,
    "frames_total": 0, "render_fps": 0.0, "eta_seconds": None,
    "job_id": None, "performance": None, "grid_style": None, "can_pause": False, "queued_jobs": [],
    "active_pid": None, "job_history": [],
}

ALLOWED_VIDEO = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v"}
ALLOWED_OUTPUT = {".mp4", ".png", ".jpg", ".jpeg", ".webp", ".zip"}
ISO3_RE = re.compile(r"^[A-Z]{3}$")


class RenderSettings(BaseModel):
    country: str = Field(default="LKA", min_length=3, max_length=5)
    countries: list[str] = Field(default_factory=list, max_length=4)
    worldwide: bool = False
    layout: str = "horizontal"
    rotation_mode: str = "cardinal"
    binarize: str = "otsu"
    mode: str = "grid"
    grid_style: str = "normal"
    performance: str = "balanced"
    grid_size: int = 4
    max_depth: int = 4
    split_accuracy: float = Field(default=0.965, ge=0.70, le=0.999)
    split_edge_accuracy: float = Field(default=0.90, ge=0.50, le=0.999)
    uniform_contour: bool = False
    edge_weight: float = Field(default=1.0, ge=0.0, le=3.0)
    frame: int = Field(default=0, ge=0)
    num_frames: int = Field(default=150, ge=1, le=10000)
    title: str = Field(default="GEO SILHOUETTE BY BUMPERCASE", max_length=48)
    single_frame: bool = False
    no_audio: bool = False
    video_codec: str = "h264"
    video_crf: int = Field(default=18, ge=14, le=35)
    video_preset: str = "medium"
    audio_bitrate: str = "192k"
    audio_offset_ms: float = Field(default=0.0, ge=-5000, le=5000)
    sample_fps: float = Field(default=0, ge=0, le=120)
    export_fps: float = Field(default=0, ge=0, le=120)

    @field_validator("title")
    @classmethod
    def migrate_legacy_video_title(cls, value: str) -> str:
        value = value.strip()
        if value.upper() == "GEO SILHOUETTE":
            return "GEO SILHOUETTE BY BUMPERCASE"
        return value

    @field_validator("country")
    @classmethod
    def validate_country(cls, value: str) -> str:
        value = value.strip().upper()
        if value != "WORLD" and not ISO3_RE.fullmatch(value):
            raise ValueError("Country must be a three-letter ISO code, or WORLD for global coverage.")
        return value

    @field_validator("layout")
    @classmethod
    def validate_layout(cls, value: str) -> str:
        value = value.strip().lower()
        if value not in {"horizontal", "vertical"}:
            raise ValueError("Layout must be horizontal or vertical.")
        return value

    @field_validator("rotation_mode")
    @classmethod
    def validate_rotation_mode(cls, value: str) -> str:
        value = value.strip().lower()
        if value not in {"cardinal", "fine"}:
            raise ValueError("Rotation mode must be cardinal or fine.")
        return value

    @field_validator("countries")
    @classmethod
    def validate_countries(cls, values: list[str]) -> list[str]:
        out: list[str] = []
        for value in values:
            code = value.strip().upper()
            if not ISO3_RE.fullmatch(code):
                raise ValueError(f"Invalid country code: {value}")
            if code not in out:
                out.append(code)
        if len(out) > 4:
            raise ValueError("Select no more than four countries at once to limit memory use.")
        return out

    @model_validator(mode="after")
    def validate_worldwide_mode(self):
        if (self.worldwide or self.country.upper() == "WORLD") and self.mode != "grid":
            raise ValueError("Worldwide terrain is supported in Grid mode only.")
        return self


class ProjectPayload(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    settings: dict[str, Any]


class PresetPayload(BaseModel):
    name: str = Field(min_length=1, max_length=48)
    settings: dict[str, Any]

class ReencodePayload(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    video_codec: str = "h264"
    video_crf: int = Field(default=18, ge=14, le=35)
    video_preset: str = "medium"


class RebuildPayload(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    video_codec: str = "h264"
    video_crf: int = Field(default=18, ge=14, le=35)
    video_preset: str = "medium"
    no_audio: bool = False
    audio_offset_ms: Optional[float] = Field(default=None, ge=-5000, le=5000)


def _replace_with_retry(source: Path, destination: Path, attempts: int = 6) -> None:
    """Replace a file atomically, retrying short-lived Windows file locks."""
    last_error: OSError | None = None
    for attempt in range(max(1, attempts)):
        try:
            os.replace(source, destination)
            return
        except OSError as exc:
            last_error = exc
            winerror = getattr(exc, "winerror", None)
            transient = isinstance(exc, PermissionError) or winerror in {5, 32, 33}
            if not transient or attempt + 1 >= attempts:
                raise
            _time.sleep(min(0.8, 0.05 * (2 ** attempt)))
    if last_error is not None:
        raise last_error


def _copy_file_atomic(source: Path, destination: Path) -> None:
    """Copy to a same-directory temporary file, then publish it atomically."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.copy.tmp")
    try:
        shutil.copy2(source, temp)
        _replace_with_retry(temp, destination)
    finally:
        temp.unlink(missing_ok=True)


def _json_write_atomic(path: Path, data: Any) -> None:
    """Write JSON via a unique same-directory temp file and keep a valid backup."""
    path.parent.mkdir(parents=True, exist_ok=True)
    backup = path.with_suffix(path.suffix + ".bak")
    if path.is_file():
        try:
            with path.open("r", encoding="utf-8") as previous:
                json.load(previous)
            backup_temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.bak.tmp")
            try:
                shutil.copy2(path, backup_temp)
                _replace_with_retry(backup_temp, backup, attempts=4)
            except OSError:
                # A locked backup must not prevent saving the new valid file.
                pass
            finally:
                backup_temp.unlink(missing_ok=True)
        except (OSError, UnicodeError, json.JSONDecodeError):
            # Never replace a known-good backup with a corrupt current file.
            pass

    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temp.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        _replace_with_retry(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _load_json(path: Path, default: Any) -> Any:
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, UnicodeError, json.JSONDecodeError):
        backup = path.with_suffix(path.suffix + ".bak")
        try:
            with backup.open("r", encoding="utf-8") as handle:
                recovered = json.load(handle)
            # Restore the primary file as well, so a one-time recovery does not
            # leave a permanently broken JSON file that fails on every launch.
            try:
                _json_write_atomic(path, recovered)
                _append_log(f"Recovered {path.name} from its last valid backup and repaired the primary file.")
            except OSError as exc:
                _append_log(f"Recovered {path.name} in memory; primary-file repair failed: {exc}")
            return recovered
        except (OSError, UnicodeError, json.JSONDecodeError):
            return default


def _append_log(message: str) -> None:
    with lock:
        state["logs"].append(message.rstrip())
        state["logs"] = state["logs"][-700:]
        state["message"] = message.strip()[-240:]


def _output_records(folder: Path) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if not folder.exists():
        return found
    entries = []
    for path in folder.iterdir():
        try:
            if path.is_file() and path.suffix.lower() in ALLOWED_OUTPUT:
                entries.append((path.stat().st_mtime, path))
        except OSError:
            continue
    for _, path in sorted(entries, key=lambda item: item[0], reverse=True):
        try:
            stat = path.stat()
            found.append({
                "name": path.name, "size": stat.st_size,
                "type": path.suffix.lower(), "modified": datetime.fromtimestamp(stat.st_mtime).isoformat(),
                "url": f"/api/output/{path.name}",
            })
        except OSError:
            continue
    return found


def _probe_source_fps(video: Path) -> float:
    probe = shutil.which("ffprobe")
    if probe:
        try:
            result = subprocess.run(
                [probe, "-v", "error", "-select_streams", "v:0", "-show_entries",
                 "stream=avg_frame_rate,r_frame_rate", "-of", "json", str(video)],
                capture_output=True, text=True, timeout=15,
            )
            if result.returncode == 0:
                streams = json.loads(result.stdout).get("streams", [])
                if streams:
                    from fractions import Fraction
                    for key in ("avg_frame_rate", "r_frame_rate"):
                        value = streams[0].get(key)
                        if value and value != "0/0":
                            rate = float(Fraction(value))
                            if 0 < rate <= 240:
                                return rate
        except (OSError, ValueError, ZeroDivisionError, subprocess.TimeoutExpired):
            pass
    return 30.0


@app.get("/")
def home():
    return FileResponse(WEB / "index.html")


@app.get("/api/health")
def health():
    engine_ok = (ENGINE / "main.py").is_file()
    journey_ok = (ENGINE / "journey.py").is_file()
    # V5 ships its engine as source in the package; no runtime patch step is needed.
    patched = engine_ok and (ENGINE / "engine_info.json").is_file()
    videos = sorted((p for p in INPUT.glob("source.*") if p.is_file()), key=lambda p: p.stat().st_mtime, reverse=True)
    return {
        "ok": True, "studio_version": VERSION, "server_pid": os.getpid(), "engine_installed": engine_ok,
        "engine_patched": patched, "engine_source_verified": patched, "journey_module": journey_ok,
        "python": sys.version.split()[0], "ffmpeg": shutil.which("ffmpeg"),
        "ffprobe": shutil.which("ffprobe"), "cpu_threads": os.cpu_count() or 1,
        "input_video": videos[0].name if videos else None,
    }


@app.get("/api/status")
def get_status():
    with lock:
        result = dict(state)
    result["outputs"] = _output_records(OUTPUT)
    result["job_history"] = list_jobs()
    if psutil is not None:
        try:
            result["system_cpu_percent"] = psutil.cpu_percent(interval=None)
            memory = psutil.virtual_memory()
            result["system_memory_percent"] = memory.percent
            result["system_memory_used_gb"] = round(memory.used / (1024 ** 3), 2)
        except Exception:
            pass
    return result


@app.get("/api/settings")
def get_settings():
    return _load_json(SETTINGS_FILE, {})


@app.put("/api/settings")
def put_settings(settings: dict[str, Any]):
    _json_write_atomic(SETTINGS_FILE, settings)
    return {"saved": True}


@app.post("/api/upload")
async def upload_video(file: UploadFile = File(...)):
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in ALLOWED_VIDEO:
        raise HTTPException(400, "Choose a supported video: MP4, MOV, MKV, AVI, WebM or M4V.")
    target = INPUT / ("source" + suffix)
    temp = INPUT / ("upload_" + uuid.uuid4().hex + suffix)
    size = 0
    try:
        with temp.open("wb") as output:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > 2 * 1024 * 1024 * 1024:
                    raise HTTPException(413, "Video exceeds the 2 GB upload limit.")
                output.write(chunk)
        _replace_with_retry(temp, target)
        for existing in INPUT.glob("source.*"):
            if existing != target and existing.is_file():
                try:
                    existing.unlink()
                except OSError:
                    pass
    except Exception:
        temp.unlink(missing_ok=True)
        raise
    finally:
        await file.close()
    with lock:
        state["message"] = f"Loaded {file.filename} ({size / 1048576:.1f} MB)"
    return {"filename": file.filename, "size": size, "stored_as": target.name, "preview_url": "/api/input/video"}


@app.get("/api/input/video")
def input_video():
    videos = sorted((p for p in INPUT.glob("source.*") if p.is_file()), key=lambda p: p.stat().st_mtime, reverse=True)
    if not videos:
        raise HTTPException(404, "No source video uploaded.")
    return FileResponse(videos[0], filename=videos[0].name)


@app.get("/api/projects")
def list_projects():
    return [{"name": p.stem, "modified": datetime.fromtimestamp(p.stat().st_mtime).isoformat()}
            for p in sorted(PROJECTS.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)]


@app.post("/api/projects")
def save_project(payload: ProjectPayload):
    safe = re.sub(r"[^A-Za-z0-9 _-]+", "", payload.name).strip().replace(" ", "_")[:64]
    if not safe:
        raise HTTPException(400, "Enter a valid project name.")
    _json_write_atomic(PROJECTS / f"{safe}.json", {"name": payload.name, "settings": payload.settings,
                                                    "saved": datetime.now().isoformat()})
    return {"saved": True, "name": payload.name}


@app.get("/api/projects/{name}")
def load_project(name: str):
    if Path(name).name != name:
        raise HTTPException(400, "Invalid project name.")
    path = PROJECTS / (Path(name).stem + ".json")
    data = _load_json(path, None)
    if data is None:
        raise HTTPException(404, "Project not found or unreadable.")
    return data


@app.get("/api/presets")
def list_presets():
    result = []
    for path in sorted(PRESETS.glob("*.json")):
        data = _load_json(path, None)
        if data:
            result.append({"name": data.get("name", path.stem), "settings": data.get("settings", {})})
    return result


@app.post("/api/presets")
def save_preset(payload: PresetPayload):
    safe = re.sub(r"[^A-Za-z0-9 _-]+", "", payload.name).strip().replace(" ", "_")[:48]
    if not safe:
        raise HTTPException(400, "Enter a valid preset name.")
    _json_write_atomic(PRESETS / f"{safe}.json", {"name": payload.name, "settings": payload.settings})
    return {"saved": True}


def _build_command(settings: RenderSettings, video: Path, out_dir: Path, output_file: Path) -> list[str]:
    engine_main = ENGINE / "main.py"
    selected = ["WORLD"] if settings.worldwide or settings.country.upper() == "WORLD" else (settings.countries or [settings.country])
    primary = selected[0]
    cmd = [sys.executable, str(engine_main), "--video", str(video.resolve()),
           "--country", primary, "--binarize", settings.binarize,
           "--mode", settings.mode, "--frame", str(settings.frame),
           "--num-frames", "1" if settings.single_frame else str(settings.num_frames),
           "--out-dir", str(out_dir.resolve()), "--output", str(output_file.resolve()),
           "--layout", settings.layout, "--rotation-mode", settings.rotation_mode]
    if len(selected) > 1:
        cmd += ["--countries", ",".join(selected)]
    if settings.mode == "grid":
        if not settings.single_frame:
            cmd += ["--frame-cache", str((out_dir / "frames").resolve())]
        if settings.grid_style == "normal":
            cmd += ["--grid-size", str(settings.grid_size)]
        else:
            cmd += ["--max-depth", str(settings.max_depth),
                    "--split-accuracy", str(settings.split_accuracy),
                    "--split-edge-accuracy", str(settings.split_edge_accuracy)]
            if settings.uniform_contour:
                cmd.append("--uniform-contour")
        cmd += ["--edge-weight", str(settings.edge_weight), "--title", settings.title]
    if settings.no_audio:
        cmd.append("--no-audio")
    if settings.audio_offset_ms:
        cmd += ["--audio-offset-ms", str(settings.audio_offset_ms)]
    if settings.sample_fps > 0 and not settings.single_frame:
        cmd += ["--sample-fps", str(settings.sample_fps)]
    if not settings.single_frame:
        cmd += ["--video-codec", settings.video_codec, "--video-crf", str(settings.video_crf),
                "--video-preset", settings.video_preset, "--audio-bitrate", settings.audio_bitrate]
        if settings.export_fps > 0:
            cmd += ["--export-fps", str(settings.export_fps)]
    return cmd


def _render_job_summary(job: dict[str, Any]) -> dict[str, Any]:
    settings: RenderSettings = job["settings"]
    return {
        "job_id": job["job_id"],
        "video": job["source_name"],
        "grid": f"{settings.grid_size}×{settings.grid_size}" if settings.grid_style == "normal" else f"Adaptive · {2 ** settings.max_depth}×{2 ** settings.max_depth}",
        "layout": settings.layout,
        "tile_source": "Worldwide" if settings.worldwide or settings.country == "WORLD" else ", ".join(settings.countries or [settings.country]),
        "created": job["created"],
    }


def _job_file(job_dir: Path) -> Path:
    return job_dir / "job.json"


def _save_job(job_dir: Path, **updates: Any) -> dict[str, Any]:
    """Persist a job lifecycle transition immediately using the atomic JSON writer."""
    path = _job_file(job_dir)
    record = _load_json(path, {}) or {}
    record.update(updates)
    record["updated"] = datetime.now().astimezone().isoformat(timespec="seconds")
    _json_write_atomic(path, record)
    return record


def _tail_text(path: Path, limit: int = 700) -> list[str]:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            lines = handle.readlines()
        return [line.rstrip("\r\n") for line in lines[-limit:]]
    except OSError:
        return []


def _job_from_record(path: Path, record: dict[str, Any]) -> dict[str, Any]:
    settings = RenderSettings.model_validate(record.get("settings", {}))
    job_dir = path.parent
    render_name = record.get("render_file") or ("frame.png" if settings.single_frame else "render.mp4")
    return {
        "job_id": str(record.get("job_id") or job_dir.name.removeprefix("job_")),
        "job_dir": job_dir,
        "render_file": job_dir / Path(render_name).name,
        "command": list(record.get("command") or []),
        "settings": settings,
        "source_name": str(record.get("source_video") or "source video"),
        "created": str(record.get("created") or ""),
    }


def _pid_matches_job(pid: int, record: dict[str, Any], job_dir: Path) -> bool:
    """Reject stale/recycled PIDs; a running PID must still be this job's engine command."""
    if pid < 1:
        return False
    if psutil is not None:
        try:
            proc_info = psutil.Process(pid)
            if not proc_info.is_running() or proc_info.status() == psutil.STATUS_ZOMBIE:
                return False
            expected_created = record.get("pid_created")
            if expected_created is not None and abs(proc_info.create_time() - float(expected_created)) > 2.0:
                return False
            command = " ".join(proc_info.cmdline()).lower()
            return "main.py" in command and str(job_dir.resolve()).lower() in command
        except (psutil.NoSuchProcess, psutil.AccessDenied, ValueError, OSError):
            return False
    try:
        os.kill(pid, 0)
        command = " ".join(str(x) for x in record.get("command", [])).lower()
        return "main.py" in command and str(job_dir.resolve()).lower() in command
    except OSError:
        return False


def _update_progress_from_line(line: str, settings: RenderSettings, started_monotonic: float) -> None:
    low = line.lower()
    if "tilebank" in low or "patches" in low:
        with lock:
            state["stage"] = "imagery"
    if "mux video" in low or "ffmpeg" in low or "saved video" in low:
        with lock:
            state["stage"] = "encoding"
    match = re.search(r"Frame\s+(\d+):", line)
    if match and not settings.single_frame:
        record = _load_json(OUTPUT / f"job_{state.get('job_id') or ''}" / "job.json", {}) or {}
        source_rate = float(record.get("source_fps") or 30.0)
        sampled_rate = float(record.get("sample_fps") or source_rate)
        stride = max(1.0, source_rate / max(sampled_rate, 0.1))
        done = min(settings.num_frames, max(0, round((int(match.group(1)) - settings.frame) / stride) + 1))
        elapsed = max(0.01, time.monotonic() - started_monotonic)
        rate = done / elapsed
        remaining = max(0, settings.num_frames - done)
        with lock:
            state["frames_done"] = done
            state["progress"] = min(99, int(done / settings.num_frames * 100))
            state["render_fps"] = round(rate, 2)
            state["eta_seconds"] = round(remaining / rate, 1) if rate > 0 else None
            state["stage"] = "rendering"
        if done == 1 or done % 5 == 0 or done >= settings.num_frames:
            active_id = state.get("job_id")
            if active_id:
                _save_job(OUTPUT / f"job_{active_id}", status="running", stage=state.get("stage"),
                          progress=state.get("progress", 0), frames_done=done,
                          message=f"Rendered {done} of {settings.num_frames} frames.")


def _archive_partial_frames(job: dict[str, Any]) -> None:
    """Preserve a stopped job's available PNGs so encoding can be retried without re-rendering."""
    job_dir: Path = job["job_dir"]
    frame_dir = job_dir / "frames"
    frames = sorted(frame_dir.glob("frame_*.png")) if frame_dir.is_dir() else []
    if not frames:
        return
    archive_path = OUTPUT / f"{job_dir.name}_frames.zip"
    if archive_path.exists():
        return
    temp_path = OUTPUT / f".{job_dir.name}_frames.{uuid.uuid4().hex}.tmp"
    try:
        with zipfile.ZipFile(temp_path, "w", compression=zipfile.ZIP_STORED) as archive:
            for frame in frames:
                archive.write(frame, arcname=frame.name)
            audio_path = frame_dir / "source_audio.m4a"
            if audio_path.is_file():
                archive.write(audio_path, arcname=audio_path.name)
            job_path = _job_file(job_dir)
            if job_path.is_file():
                archive.write(job_path, arcname="job.json")
        _replace_with_retry(temp_path, archive_path)
        _append_log(f"Archived {len(frames)} partial frame(s) for recovery: {archive_path.name}")
    except OSError as exc:
        _append_log(f"WARNING: partial frames remain in {frame_dir}, but recovery archive failed: {exc}")
    finally:
        temp_path.unlink(missing_ok=True)


def _render_output_is_valid(path: Path) -> bool:
    """Validate a detached renderer's output when its original parent process is gone.

    After a Studio restart the new server is not the renderer's parent, so the
    operating system may no longer provide its exit code. A decodable PNG or a
    probeable MP4 lets the Studio distinguish a completed output from a partial
    file left by an interrupted render.
    """
    try:
        if not path.is_file() or path.stat().st_size < 16:
            return False
        suffix = path.suffix.lower()
        if suffix == ".png":
            from PIL import Image
            with Image.open(path) as image_file:
                image_file.verify()
            return True
        if suffix == ".mp4":
            probe = shutil.which("ffprobe")
            if not probe:
                return False
            result = subprocess.run(
                [probe, "-v", "error", "-select_streams", "v:0",
                 "-show_entries", "stream=codec_type", "-show_entries", "format=duration",
                 "-of", "json", str(path)],
                capture_output=True, text=True, timeout=20,
            )
            if result.returncode != 0:
                return False
            details = json.loads(result.stdout or "{}")
            has_video = any(item.get("codec_type") == "video" for item in details.get("streams", []))
            duration = float(details.get("format", {}).get("duration") or 0)
            return has_video and duration > 0 and duration < float("inf")
    except (OSError, ValueError, TypeError, ImportError, subprocess.SubprocessError, json.JSONDecodeError):
        return False
    return False


def _finish_render_job(job: dict[str, Any], code: int | None, duration: float, interrupted: bool = False) -> None:
    """Publish render outputs and persist the final state. Safe to call after a server restart."""
    job_dir: Path = job["job_dir"]
    render_file: Path = job["render_file"]
    frame_dir = job_dir / "frames"
    frame_images = sorted(frame_dir.glob("frame_*.png")) if frame_dir.is_dir() else []
    if code is None and _render_output_is_valid(render_file):
        # The child process completed while a previous Studio server was down.
        # It is no longer our OS child, so its exit code cannot always be waited on.
        code = 0
        interrupted = False
    if frame_images:
        frame_archive = OUTPUT / f"{job_dir.name}_frames.zip"
        archive_temp = OUTPUT / f".{job_dir.name}_frames.{uuid.uuid4().hex}.tmp"
        try:
            with zipfile.ZipFile(archive_temp, "w", compression=zipfile.ZIP_STORED) as archive:
                for frame_path in frame_images:
                    archive.write(frame_path, arcname=frame_path.name)
                audio_track = frame_dir / "source_audio.m4a"
                if audio_track.is_file():
                    archive.write(audio_track, arcname="source_audio.m4a")
                metadata_path = _job_file(job_dir)
                if metadata_path.is_file():
                    archive.write(metadata_path, arcname="job.json")
            _replace_with_retry(archive_temp, frame_archive)
            _append_log(f"Preserved {len(frame_images)} frames and available audio/metadata: {frame_archive.name}")
        except OSError as archive_error:
            _append_log(f"WARNING: frames remain in {frame_dir}, but the ZIP archive could not be written: {archive_error}")
        finally:
            archive_temp.unlink(missing_ok=True)

    dest = None
    if code == 0 and render_file.is_file():
        dest = OUTPUT / f"{job_dir.name}_{render_file.name}"
        _copy_file_atomic(render_file, dest)
        silhouette = job_dir / "silhouette.png"
        if silhouette.is_file():
            _copy_file_atomic(silhouette, OUTPUT / f"{job_dir.name}_silhouette.png")

    finished = time.time()
    existing_record = _load_json(_job_file(job_dir), {}) or {}
    if existing_record.get("status") == "cancelled":
        status, stage, message = "cancelled", "cancelled", "Render cancellation completed. Any generated frames were preserved."
    elif interrupted:
        status, stage = "interrupted", "interrupted"
        message = "The renderer stopped while the Studio server was unavailable. Any completed frames were preserved; retry the job or rebuild from its saved frames."
    elif code == 0 and dest is not None:
        status, stage, message = "complete", "complete", f"Render complete in {duration:.1f}s."
    else:
        status, stage = "error", "error"
        message = f"Render stopped with exit code {code}. Check the job log and preserved frames."

    _save_job(job_dir, status=status, stage=stage, progress=100 if status == "complete" else state.get("progress", 0),
              frames_done=(1 if job["settings"].single_frame else job["settings"].num_frames) if status == "complete" else state.get("frames_done", 0),
              return_code=code, finished=finished, message=message, output_file=dest.name if dest else None,
              pid=None, pid_created=None)
    with lock:
        state.update(running=False, status=status, stage=stage, message=message,
                     return_code=code, progress=100 if status == "complete" else state.get("progress", 0),
                     frames_done=(1 if job["settings"].single_frame else job["settings"].num_frames) if status == "complete" else state.get("frames_done", 0),
                     eta_seconds=0 if status == "complete" else None, finished=finished, active_pid=None, can_pause=False)
    if status == "complete":
        _append_log(f"Published output: {dest.name}")
    elif status == "interrupted":
        _append_log(message)
    else:
        _append_log(message)

    # Keep the source snapshot for failed/interrupted jobs so Retry can reproduce them.
    if status == "complete":
        for source_copy in job_dir.glob("source.*"):
            source_copy.unlink(missing_ok=True)


def _monitor_engine_process(job: dict[str, Any], pid: int, process_obj: subprocess.Popen | None = None,
                            start_at_end: bool = False) -> None:
    """Tail a file-backed engine log and monitor a detached process across server restarts."""
    global process, current_pause_file
    job_dir: Path = job["job_dir"]
    log_path = job_dir / "engine.log"
    record = _load_json(_job_file(job_dir), {}) or {}
    settings: RenderSettings = job["settings"]
    source_time = float(record.get("started") or time.time())
    elapsed_before = max(0.0, time.time() - source_time) if start_at_end else 0.0
    started_monotonic = time.monotonic() - elapsed_before
    offset = log_path.stat().st_size if start_at_end and log_path.exists() else 0
    if start_at_end:
        with lock:
            state["logs"] = _tail_text(log_path)
    pause_file = job_dir / ".studio_pause"
    current_pause_file = pause_file
    code: int | None = None
    last_read = time.monotonic()
    while True:
        try:
            if log_path.is_file():
                with log_path.open("r", encoding="utf-8", errors="replace") as log:
                    log.seek(offset)
                    chunk = log.read()
                    offset = log.tell()
                if chunk:
                    for line in chunk.splitlines():
                        if line.strip():
                            _append_log(line)
                            _update_progress_from_line(line, settings, started_monotonic)
        except OSError as exc:
            _append_log(f"Could not read engine log: {exc}")

        if process_obj is not None:
            code = process_obj.poll()
            alive = code is None
        else:
            alive = _pid_matches_job(pid, _load_json(_job_file(job_dir), record) or record, job_dir)
        if not alive:
            if process_obj is not None:
                try:
                    code = process_obj.wait(timeout=0.2)
                except Exception:
                    pass
            elif psutil is not None:
                try:
                    code = psutil.Process(pid).wait(timeout=0.2)
                except (psutil.NoSuchProcess, psutil.TimeoutExpired, psutil.AccessDenied, OSError):
                    code = None
            break
        time.sleep(0.5)
        last_read = time.monotonic()

    # Flush any last lines written as the child exited.
    try:
        if log_path.is_file():
            with log_path.open("r", encoding="utf-8", errors="replace") as log:
                log.seek(offset)
                for line in log.read().splitlines():
                    if line.strip():
                        _append_log(line)
                        _update_progress_from_line(line, settings, started_monotonic)
    except OSError:
        pass

    duration = max(0.0, time.time() - source_time)
    _finish_render_job(job, code, duration, interrupted=(code is None))
    with lock:
        if current_pause_file == pause_file:
            current_pause_file = None
        if process_obj is not None and process is process_obj:
            process = None
    pause_file.unlink(missing_ok=True)
    _advance_render_queue()


def _monitor_recovered_engine(job: dict[str, Any], pid: int) -> None:
    """Keep a reattached job from leaving the UI stuck if log monitoring itself fails."""
    try:
        _monitor_engine_process(job, pid, None, True)
    except Exception as exc:
        _append_log(f"Recovered-job monitor error: {exc}")
        try:
            _save_job(job["job_dir"], status="error", stage="error", finished=time.time(),
                      pid=None, message=f"The Studio could not continue monitoring this renderer: {exc}")
        except OSError:
            pass
        with lock:
            state.update(running=False, status="error", stage="error",
                         message=f"The Studio could not continue monitoring this renderer: {exc}",
                         finished=time.time(), active_pid=None, can_pause=False)
        _advance_render_queue()


def _restore_runtime_state() -> None:
    """Rebuild the persistent queue and reconnect to a detached engine after server restart."""
    global current_pause_file
    queue_records: list[tuple[str, dict[str, Any], Path]] = []
    active: tuple[dict[str, Any], dict[str, Any]] | None = None
    for job_json in OUTPUT.glob("job_*/job.json"):
        record = _load_json(job_json, None)
        if not isinstance(record, dict) or not record.get("job_id"):
            continue
        status = record.get("status")
        try:
            job = _job_from_record(job_json, record)
        except Exception as exc:
            _append_log(f"Skipped unrecoverable job record {job_json}: {exc}")
            continue
        if status == "queued":
            queue_records.append((str(record.get("queued_at") or record.get("created") or ""), record, job_json))
        elif status in {"starting", "running", "paused"}:
            pid = int(record.get("pid") or 0)
            if _pid_matches_job(pid, record, job["job_dir"]):
                active = (job, record)
            elif _render_output_is_valid(job["render_file"]):
                # The engine may have completed just before the Studio server stopped.
                _finish_render_job(job, 0, max(0.0, time.time() - float(record.get("started") or time.time())))
            else:
                _archive_partial_frames(job)
                _save_job(job["job_dir"], status="interrupted", stage="interrupted", finished=time.time(), pid=None,
                          message="Studio restarted but the renderer process was no longer running. Any completed frames were archived; retry the job or rebuild its frame archive.")
        elif status in {None, "pending"}:
            # A server can stop in the small gap between writing a new job record
            # and transitioning it to queued/starting. Recover that job instead
            # of leaving it permanently stranded in Job History.
            snapshot_name = Path(str(record.get("source_snapshot") or "")).name
            snapshot = job["job_dir"] / snapshot_name if snapshot_name else None
            if snapshot is not None and snapshot.is_file() and not snapshot.is_symlink():
                queued_at = str(record.get("queued_at") or record.get("created") or datetime.now().astimezone().isoformat(timespec="seconds"))
                _save_job(job["job_dir"], status="queued", stage="queued", queued_at=queued_at,
                          pid=None, pid_created=None,
                          message="Recovered a job that was saved before the previous Studio session stopped.")
                refreshed = _load_json(job_json, record) or record
                queue_records.append((queued_at, refreshed, job_json))
            else:
                _save_job(job["job_dir"], status="interrupted", stage="interrupted", finished=time.time(),
                          pid=None, pid_created=None,
                          message="The Studio stopped before this job entered the render queue, and its source snapshot is missing.")

    queue_records.sort(key=lambda item: item[0])
    for _, record, job_json in queue_records:
        try:
            render_queue.append(_job_from_record(job_json, record))
        except Exception as exc:
            _append_log(f"Could not restore queued job {job_json.parent.name}: {exc}")

    if active:
        job, record = active
        log_path = job["job_dir"] / "engine.log"
        pid = int(record.get("pid") or 0)
        with lock:
            state.update(running=True, status=record.get("status", "running"), stage=record.get("stage", "rendering"),
                         message="Reconnected to a render that continued while the Studio server was closed.",
                         job_id=job["job_id"], active_pid=pid, started=record.get("started"),
                         progress=int(record.get("progress") or 0), frames_done=int(record.get("frames_done") or 0),
                         frames_total=1 if job["settings"].single_frame else job["settings"].num_frames,
                         performance=job["settings"].performance, grid_style=job["settings"].grid_style,
                         logs=_tail_text(log_path), queued_jobs=[_render_job_summary(x) for x in render_queue],
                         can_pause=True, finished=None, return_code=None)
        current_pause_file = job["job_dir"] / ".studio_pause"
        threading.Thread(target=_monitor_recovered_engine, args=(job, pid), daemon=True).start()
    else:
        with lock:
            state.update(running=False, status="idle", stage="idle", active_pid=None,
                         queued_jobs=[_render_job_summary(x) for x in render_queue], can_pause=False)
        _advance_render_queue()


@app.on_event("startup")
def _startup_recovery() -> None:
    _restore_runtime_state()


@app.get("/api/jobs")
def list_jobs():
    jobs = []
    for path in OUTPUT.glob("job_*/job.json"):
        record = _load_json(path, None)
        if not isinstance(record, dict):
            continue
        jobs.append({
            "job_id": record.get("job_id", path.parent.name.removeprefix("job_")),
            "status": record.get("status", "unknown"),
            "stage": record.get("stage", ""),
            "created": record.get("created", ""),
            "updated": record.get("updated", ""),
            "video": record.get("source_video", ""),
            "message": record.get("message", ""),
            "output_file": record.get("output_file"),
            "frames_done": record.get("frames_done", 0),
            "frames_total": record.get("frames_total", 0),
            "retryable": record.get("status") in {"error", "interrupted", "cancelled"} and any(path.parent.glob("source.*")),
        })
    return sorted(jobs, key=lambda x: x.get("created", ""), reverse=True)[:75]


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", job_id):
        raise HTTPException(400, "Invalid job ID.")
    path = OUTPUT / f"job_{job_id}" / "job.json"
    record = _load_json(path, None)
    if not isinstance(record, dict):
        raise HTTPException(404, "Job not found.")
    log_path = path.parent / "engine.log"
    record["recent_log"] = _tail_text(log_path, 200)
    return record


@app.post("/api/jobs/{job_id}/retry")
def retry_job(job_id: str):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", job_id):
        raise HTTPException(400, "Invalid job ID.")
    old_dir = OUTPUT / f"job_{job_id}"
    old_record = _load_json(_job_file(old_dir), None)
    if not isinstance(old_record, dict) or old_record.get("status") not in {"error", "interrupted", "cancelled"}:
        raise HTTPException(409, "Only failed, interrupted or cancelled jobs can be retried.")
    old_sources = list(old_dir.glob("source.*"))
    if not old_sources:
        raise HTTPException(410, "The original source snapshot is no longer available. Upload the video and start a new render.")
    settings = RenderSettings.model_validate(old_record.get("settings", {}))
    retry_id = datetime.now().strftime("%Y%m%d_%H%M%S") + "_retry_" + uuid.uuid4().hex[:6]
    job_dir = OUTPUT / ("job_" + retry_id)
    job_dir.mkdir(parents=True, exist_ok=False)
    source_snapshot = job_dir / old_sources[0].name
    shutil.copy2(old_sources[0], source_snapshot)
    render_file = job_dir / ("frame.png" if settings.single_frame else "render.mp4")
    command = _build_command(settings, source_snapshot, job_dir, render_file)
    created = datetime.now().astimezone().isoformat(timespec="seconds")
    record = dict(old_record)
    record.update(job_id=retry_id, created=created, updated=created, status="queued", stage="queued",
                  command=command, render_file=render_file.name, source_snapshot=source_snapshot.name,
                  pid=None, pid_created=None, return_code=None, progress=0, frames_done=0,
                  frames_total=1 if settings.single_frame else settings.num_frames,
                  message="Retry queued.", output_file=None, retry_of=job_id, queued_at=created, started=None, finished=None)
    _json_write_atomic(_job_file(job_dir), record)
    job = {"job_id": retry_id, "job_dir": job_dir, "render_file": render_file,
           "command": command, "settings": settings, "source_name": old_record.get("source_video", "source video"), "created": created}
    was_queued = False
    with lock:
        if state["running"] or render_queue:
            if len(render_queue) >= 10:
                shutil.rmtree(job_dir, ignore_errors=True)
                raise HTTPException(429, "The render queue is full (10 waiting jobs).")
            render_queue.append(job)
            state["queued_jobs"] = [_render_job_summary(x) for x in render_queue]
            was_queued = True
        else:
            _activate_render_job(job)
    return {"queued": was_queued, "job_id": retry_id}


def _activate_render_job(job: dict[str, Any]) -> None:
    global current_pause_file
    settings = job["settings"]
    cmd = job["command"]
    job_dir = job["job_dir"]
    render_file = job["render_file"]
    with lock:
        current_pause_file = job_dir / ".studio_pause"
        current_pause_file.unlink(missing_ok=True)
        state.update({
            "running": True, "status": "starting", "stage": "preparing",
            "message": "Preparing render…", "logs": [], "started": time.time(),
            "finished": None, "return_code": None, "progress": 0,
            "frames_done": 0, "frames_total": 1 if settings.single_frame else settings.num_frames,
            "render_fps": 0.0, "eta_seconds": None, "job_id": job["job_id"],
            "active_pid": None, "performance": settings.performance, "grid_style": settings.grid_style,
            "can_pause": True, "command": cmd,
            "queued_jobs": [_render_job_summary(item) for item in render_queue],
        })
    _save_job(job_dir, status="starting", stage="preparing", command=cmd,
              render_file=render_file.name, started=time.time(), progress=0, frames_done=0,
              frames_total=1 if settings.single_frame else settings.num_frames,
              message="Preparing render…", pid=None, pid_created=None)
    threading.Thread(target=run_process, args=(cmd, settings, job_dir, render_file), daemon=True).start()


def _advance_render_queue() -> None:
    with lock:
        if state.get("running") or not render_queue:
            state["queued_jobs"] = [_render_job_summary(item) for item in render_queue]
            if not state.get("running"):
                state["can_pause"] = False
            return
        next_job = render_queue.pop(0)
        state["queued_jobs"] = [_render_job_summary(item) for item in render_queue]
        _activate_render_job(next_job)


@app.post("/api/render")
def render(settings: RenderSettings):
    if not (ENGINE / "main.py").exists():
        raise HTTPException(400, "Geo-Silhouette engine is missing. Run SETUP.bat first.")
    videos = sorted((p for p in INPUT.glob("source.*") if p.is_file()), key=lambda p: p.stat().st_mtime, reverse=True)
    if not videos:
        raise HTTPException(400, "Upload a source video first.")
    if settings.binarize not in {"otsu", "bg_diff", "edge", "adaptive"}:
        raise HTTPException(400, "Invalid silhouette extraction mode.")
    if settings.mode not in {"grid", "single"}:
        raise HTTPException(400, "Invalid matching mode.")
    if settings.grid_style not in {"normal", "adaptive"}:
        raise HTTPException(400, "Invalid grid style.")
    if settings.performance not in {"fast", "balanced", "quality"}:
        raise HTTPException(400, "Invalid performance profile.")
    if settings.grid_size not in {4, 8, 16} or settings.max_depth not in {2, 3, 4}:
        raise HTTPException(400, "Normal grid sizes must be 4, 8 or 16; adaptive levels must be 4×4, 8×8 or 16×16.")
    if settings.video_codec not in {"h264", "h265"}:
        raise HTTPException(400, "Choose H.264 or H.265 encoding.")
    if settings.video_preset not in {"ultrafast", "fast", "medium", "slow", "veryslow"}:
        raise HTTPException(400, "Invalid FFmpeg encoding preset.")
    if settings.audio_bitrate not in {"128k", "192k", "256k", "320k"}:
        raise HTTPException(400, "Choose an audio bitrate between 128k and 320k.")
    selected_countries = settings.countries or [settings.country]
    if settings.mode == "single" and (not settings.single_frame or selected_countries != ["VNM"]):
        raise HTTPException(400, "The upstream single-region mode currently supports one VNM frame only. Choose Grid mode for other countries or videos.")
    if not settings.single_frame and shutil.which("ffmpeg") is None:
        raise HTTPException(400, "FFmpeg was not found. Install it and ensure ffmpeg.exe is on PATH, then restart START.bat.")

    source = videos[0]
    job_id = datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]
    job_dir = OUTPUT / ("job_" + job_id)
    job_dir.mkdir(parents=True, exist_ok=True)
    source_snapshot = job_dir / ("source" + source.suffix.lower())
    try:
        # A hard link freezes the file identity without duplicating a large upload.
        # If the filesystem disallows hard links, fall back to a normal copy.
        try:
            os.link(source, source_snapshot)
        except OSError:
            shutil.copy2(source, source_snapshot)
    except OSError as exc:
        shutil.rmtree(job_dir, ignore_errors=True)
        raise HTTPException(500, f"Could not snapshot the input video for this render: {exc}")

    extension = ".png" if settings.single_frame else ".mp4"
    render_file = job_dir / ("frame" + extension if settings.single_frame else "render.mp4")
    cmd = _build_command(settings, source_snapshot, job_dir, render_file)
    source_fps = _probe_source_fps(source_snapshot)
    effective_sample_fps = min(source_fps, settings.sample_fps) if settings.sample_fps > 0 else source_fps
    created = datetime.now().isoformat()
    _json_write_atomic(job_dir / "job.json", {
        "job_id": job_id, "settings": settings.model_dump(),
        "source_video": source.name, "source_snapshot": source_snapshot.name,
        "source_fps": source_fps, "sample_fps": effective_sample_fps,
        "created": created, "updated": created, "status": "pending", "stage": "pending",
        "command": cmd, "render_file": render_file.name,
        "frames_done": 0, "frames_total": 1 if settings.single_frame else settings.num_frames,
        "progress": 0, "message": "Render created.",
    })
    job = {
        "job_id": job_id, "job_dir": job_dir, "render_file": render_file,
        "command": cmd, "settings": settings, "source_name": source.name, "created": created,
    }
    with lock:
        if state["running"] or render_queue:
            if len(render_queue) >= 10:
                shutil.rmtree(job_dir, ignore_errors=True)
                raise HTTPException(429, "The render queue is full (10 waiting jobs).")
            render_queue.append(job)
            position = len(render_queue)
            _save_job(job_dir, status="queued", stage="queued", queued_at=datetime.now().astimezone().isoformat(timespec="seconds"),
                      message=f"Waiting in render queue at position {position}.")
            state["queued_jobs"] = [_render_job_summary(item) for item in render_queue]
            _append_log(f"Queued render {job_id} at position {position} (queue position saved to disk).")
            return {"started": False, "queued": True, "position": position, "job_id": job_id}
        _activate_render_job(job)
    return {"started": True, "queued": False, "job_id": job_id}


def run_process(cmd: list[str], settings: RenderSettings, job_dir: Path, render_file: Path) -> None:
    global process
    selected = settings.countries or [settings.country]
    try:
        cpu_count = os.cpu_count() or 4
        if settings.performance == "fast":
            threads = max(1, min(2, cpu_count))
        elif settings.performance == "quality":
            threads = max(1, min(8, cpu_count))
        else:
            threads = max(1, min(6, max(1, cpu_count - 1)))
        env = os.environ.copy()
        for key in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
            env[key] = str(threads)
        env["OPENCV_FOR_THREADS_NUM"] = str(threads)
        env["GEO_SILHOUETTE_WORKERS"] = str(threads)
        env["PYTHONUNBUFFERED"] = "1"
        pause_file = job_dir / ".studio_pause"
        pause_file.unlink(missing_ok=True)
        env["GEO_SILHOUETTE_PAUSE_FILE"] = str(pause_file)
        source_label = "worldwide terrain" if settings.worldwide or settings.country == "WORLD" else f"{len(selected)} country/countries"
        _append_log(f"V5 job started · {source_label} · {settings.layout} layout · {settings.rotation_mode} rotation · {threads} native threads")
        _append_log("Countries: " + ", ".join(selected))
        with lock:
            state.update(status="running", stage="rendering", message="Rendering satellite imagery…")
        log_path = job_dir / "engine.log"
        with log_path.open("a", encoding="utf-8", errors="replace", buffering=1) as log_handle:
            kwargs: dict[str, Any] = {}
            if os.name == "nt":
                kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0x00000008) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            else:
                kwargs["start_new_session"] = True
            process = subprocess.Popen(cmd, cwd=ENGINE, stdout=log_handle, stderr=subprocess.STDOUT,
                                       text=True, env=env, **kwargs)
            pid_created = None
            if psutil is not None:
                try:
                    pid_created = psutil.Process(process.pid).create_time()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
            _save_job(job_dir, status="running", stage="rendering", pid=process.pid,
                      pid_created=pid_created, started=time.time(), message="Rendering satellite imagery…")
            with lock:
                state["active_pid"] = process.pid
            record = _load_json(_job_file(job_dir), {}) or {}
            job = {"job_id": record.get("job_id", job_dir.name.removeprefix("job_")),
                   "job_dir": job_dir, "render_file": render_file, "command": cmd,
                   "settings": settings, "source_name": record.get("source_video", "source video"),
                   "created": record.get("created", "")}
            _monitor_engine_process(job, process.pid, process, False)
    except Exception as exc:
        if process is not None and process.poll() is None:
            try:
                process.terminate()
            except OSError:
                pass
        _append_log(f"Studio error: {exc}")
        _save_job(job_dir, status="error", stage="error", message=str(exc), finished=time.time(), pid=None)
        with lock:
            state.update(running=False, status="error", stage="error", message=str(exc),
                         finished=time.time(), active_pid=None, can_pause=False)
        _advance_render_queue()


def _run_reencode(source: Path, payload: ReencodePayload) -> None:
    global process
    try:
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise RuntimeError("FFmpeg was not found on PATH.")
        codec = "libx265" if payload.video_codec == "h265" else "libx264"
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        target = OUTPUT / f"{source.stem}_reencoded_{stamp}.mp4"
        temp_target = OUTPUT / f".{target.stem}.{uuid.uuid4().hex}.tmp.mp4"
        command = [ffmpeg, "-y", "-i", str(source), "-map", "0:v:0", "-map", "0:a?",
                   "-c:v", codec, "-crf", str(payload.video_crf), "-preset", payload.video_preset,
                   "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart"]
        if codec == "libx265":
            command += ["-tag:v", "hvc1"]
        command.append(str(temp_target))
        with lock:
            state.update(status="running", stage="encoding", message="Re-encoding existing video…", command=command,
                          logs=state.get("logs", [])[-100:], progress=0, frames_done=0, frames_total=0,
                          started=time.time(), finished=None, return_code=None)
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   text=True, bufsize=1, errors="replace")
        for line in process.stdout or []:
            _append_log(line.rstrip())
        code = process.wait()
        if code == 0 and temp_target.is_file():
            _replace_with_retry(temp_target, target)
        else:
            temp_target.unlink(missing_ok=True)
        with lock:
            state.update(running=False, status="complete" if code == 0 and target.is_file() else "error",
                         stage="complete" if code == 0 and target.is_file() else "error", progress=100 if code == 0 and target.is_file() else 0,
                         message=f"Re-encode complete: {target.name}" if code == 0 and target.is_file() else f"FFmpeg re-encode failed with exit code {code} or did not create its output.",
                         return_code=code, finished=time.time())
    except Exception as exc:
        _append_log(f"Re-encode error: {exc}")
        with lock:
            state.update(running=False, status="error", stage="error", message=str(exc), finished=time.time())
    finally:
        process = None
        _advance_render_queue()


@app.post("/api/reencode")
def reencode(payload: ReencodePayload):
    global process
    if Path(payload.filename).name != payload.filename:
        raise HTTPException(400, "Invalid source filename.")
    if payload.video_codec not in {"h264", "h265"}:
        raise HTTPException(400, "Choose H.264 or H.265.")
    if payload.video_preset not in {"ultrafast", "fast", "medium", "slow", "veryslow"}:
        raise HTTPException(400, "Invalid FFmpeg encoding preset.")
    source = OUTPUT / payload.filename
    if not source.is_file() or source.suffix.lower() != ".mp4":
        raise HTTPException(404, "Source MP4 not found in the render library.")
    with lock:
        if state["running"]:
            raise HTTPException(409, "A render or encoding job is already running.")
        state["running"] = True
        state["can_pause"] = False
        state["job_id"] = "reencode_" + uuid.uuid4().hex[:8]
    threading.Thread(target=_run_reencode, args=(source, payload), daemon=True).start()
    return {"started": True, "message": "Re-encoding started."}


def _run_rebuild(job_dir: Path, archive_path: Path, payload: RebuildPayload) -> None:
    global process
    try:
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise RuntimeError("FFmpeg was not found on PATH.")
        with tempfile.TemporaryDirectory(prefix="geo_silhouette_rebuild_", dir=WORK) as temp_name:
            recovery_dir = Path(temp_name)
            frames_dir = recovery_dir / "frames"
            frames_dir.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(archive_path, "r") as source_zip:
                allowed = []
                for info in source_zip.infolist():
                    name = Path(info.filename).name
                    if name.startswith("frame_") and name.endswith(".png") or name in {"source_audio.m4a", "job.json"}:
                        if not info.is_dir():
                            allowed.append((info, name))
                frame_members = [name for _, name in allowed if name.startswith("frame_") and name.endswith(".png")]
                if not frame_members:
                    raise RuntimeError("The selected ZIP does not contain retained PNG frames.")
                for info, name in allowed:
                    target_dir = frames_dir if name.startswith("frame_") or name == "source_audio.m4a" else recovery_dir
                    with source_zip.open(info, "r") as incoming, (target_dir / name).open("wb") as outgoing:
                        shutil.copyfileobj(incoming, outgoing)
            frame_files = sorted(frames_dir.glob("frame_*.png"))
            frame_pattern = frames_dir / "frame_%05d.png"
            metadata = _load_json(recovery_dir / "job.json", None)
            if not isinstance(metadata, dict):
                metadata = _load_json(job_dir / "job.json", None)
            if not isinstance(metadata, dict):
                raise RuntimeError("The job settings needed to rebuild this video are missing from the frame archive.")
            settings = metadata.get("settings", {})
            source_fps = float(metadata.get("source_fps") or 30.0)
            sample_fps = float(metadata.get("sample_fps") or source_fps)
            output_fps = float(settings.get("export_fps") or sample_fps)
            start_frame = max(0, int(settings.get("frame", 0)))
            audio_path = frames_dir / "source_audio.m4a"
            use_audio = audio_path.is_file() and not (payload.no_audio or settings.get("no_audio", False))
            audio_offset_ms = (payload.audio_offset_ms if payload.audio_offset_ms is not None
                               else float(settings.get("audio_offset_ms", 0.0)))
            target = OUTPUT / f"{job_dir.name}_rebuilt_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.mp4"
            temp_target = OUTPUT / f".{target.stem}.{uuid.uuid4().hex}.tmp.mp4"
            command = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-framerate", str(sample_fps),
                       "-start_number", "0", "-i", str(frame_pattern)]
            if use_audio:
                if audio_offset_ms:
                    command += ["-itsoffset", f"{audio_offset_ms / 1000.0:.6f}"]
                command += ["-ss", f"{start_frame / source_fps:.6f}", "-i", str(audio_path),
                            "-map", "0:v:0", "-map", "1:a:0", "-c:a", "aac", "-b:a", "192k", "-af", "apad", "-shortest"]
            else:
                command += ["-map", "0:v:0"]
            if output_fps > 0:
                command += ["-vf", f"fps={output_fps:g}"]
            codec = "libx265" if payload.video_codec == "h265" else "libx264"
            command += ["-c:v", codec, "-preset", payload.video_preset, "-pix_fmt", "yuv420p",
                        "-crf", str(payload.video_crf)]
            if codec == "libx265":
                command += ["-tag:v", "hvc1"]
            command += ["-movflags", "+faststart", str(temp_target)]
            with lock:
                state.update(status="running", stage="encoding", message="Rebuilding MP4 from retained PNG frames…",
                             command=command, logs=state.get("logs", [])[-100:], progress=0,
                             frames_done=len(frame_files), frames_total=len(frame_files), started=time.time(),
                             finished=None, return_code=None)
            _append_log(f"Rebuilding {len(frame_files)} retained frames from {archive_path.name}.")
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                       text=True, bufsize=1, errors="replace")
            for line in process.stdout or []:
                _append_log(line.rstrip())
            code = process.wait()
            if code == 0 and temp_target.is_file():
                _replace_with_retry(temp_target, target)
            else:
                temp_target.unlink(missing_ok=True)
            with lock:
                state.update(running=False, status="complete" if code == 0 and target.is_file() else "error",
                             stage="complete" if code == 0 and target.is_file() else "error", progress=100 if code == 0 and target.is_file() else 0,
                             message=f"MP4 rebuilt from retained frames: {target.name}" if code == 0 and target.is_file() else
                                     f"Frame-to-video rebuild failed with FFmpeg exit code {code} or did not create its output.",
                             return_code=code, finished=time.time(), eta_seconds=0 if code == 0 else None)
            if code != 0 or not target.is_file():
                temp_target.unlink(missing_ok=True)
                target.unlink(missing_ok=True)
    except Exception as exc:
        _append_log(f"Frame rebuild error: {exc}")
        with lock:
            state.update(running=False, status="error", stage="error", message=str(exc), finished=time.time())
    finally:
        process = None
        _advance_render_queue()


@app.post("/api/rebuild")
def rebuild_from_frames(payload: RebuildPayload):
    if Path(payload.filename).name != payload.filename or not payload.filename.endswith("_frames.zip"):
        raise HTTPException(400, "Choose a retained *_frames.zip archive from the render library.")
    if payload.video_codec not in {"h264", "h265"}:
        raise HTTPException(400, "Choose H.264 or H.265.")
    if payload.video_preset not in {"ultrafast", "fast", "medium", "slow", "veryslow"}:
        raise HTTPException(400, "Invalid FFmpeg encoding preset.")
    archive = OUTPUT / payload.filename
    if not archive.is_file():
        raise HTTPException(404, "Retained frame archive not found.")
    job_name = payload.filename[:-len("_frames.zip")]
    job_dir = OUTPUT / job_name
    try:
        with zipfile.ZipFile(archive, "r") as source_zip:
            if not any(Path(info.filename).name.startswith("frame_") and Path(info.filename).name.endswith(".png")
                       for info in source_zip.infolist()):
                raise HTTPException(400, "The selected archive contains no rendered PNG frames.")
    except zipfile.BadZipFile:
        raise HTTPException(400, "The selected frame archive is damaged.")
    with lock:
        if state["running"]:
            raise HTTPException(409, "A render or encoding job is already running.")
        state["running"] = True
        state["can_pause"] = False
        state["job_id"] = "rebuild_" + uuid.uuid4().hex[:8]
    threading.Thread(target=_run_rebuild, args=(job_dir, archive, payload), daemon=True).start()
    return {"started": True, "message": "Frame-to-video rebuild started."}


def _pause_current_render():
    if not state.get("running") or not state.get("can_pause") or current_pause_file is None:
        raise HTTPException(409, "There is no pausable render running.")
    if state.get("status") == "paused":
        return {"paused": True, "message": "Render is already paused."}
    current_pause_file.touch(exist_ok=True)
    with lock:
        state.update(status="paused", stage="paused", message="Paused at the next frame boundary. The current frame will finish first.")
    return {"paused": True}


@app.post("/api/resume")
def resume_render():
    if not state.get("running") or not state.get("can_pause") or current_pause_file is None:
        raise HTTPException(409, "There is no paused or pausable render to resume.")
    current_pause_file.unlink(missing_ok=True)
    with lock:
        state.update(status="running", stage="rendering", message="Render resumed.")
    return {"resumed": True}


@app.post("/api/pause")
def pause_render_route():
    return _pause_current_render()


@app.get("/api/diagnostics")
def diagnostics_report():
    health_data = health()
    status_data = get_status()
    lines = [
        f"Geo-Silhouette Studio diagnostics ({VERSION})",
        f"Generated: {datetime.now().astimezone().isoformat()}",
        "",
        "[Environment]",
        f"Python: {health_data['python']}",
        f"Platform: {sys.platform}",
        f"CPU threads: {health_data['cpu_threads']}",
        f"FFmpeg: {health_data['ffmpeg'] or 'NOT FOUND'}",
        f"FFprobe: {health_data['ffprobe'] or 'NOT FOUND'}",
        f"Engine installed: {health_data['engine_installed']}",
        f"Bundled engine source verified: {health_data['engine_source_verified']}",
        f"Input video: {health_data['input_video'] or 'NONE'}",
        "",
        "[Render state]",
        f"Status: {status_data.get('status')}",
        f"Stage: {status_data.get('stage')}",
        f"Job ID: {status_data.get('job_id')}",
        f"Return code: {status_data.get('return_code')}",
        f"Frames: {status_data.get('frames_done')} / {status_data.get('frames_total')}",
        f"Performance profile: {status_data.get('performance')}",
        f"Grid style: {status_data.get('grid_style')}",
        "",
        "[Recent console output]",
        *(status_data.get('logs') or ["No console output recorded."]),
        "",
        "[Queued renders]",
        *([f"{item['job_id']} | {item['video']} | {item['grid']}" for item in status_data.get("queued_jobs", [])] or ["No queued renders."]),
        "",
        "[Output files]",
    ]
    for item in status_data.get("outputs", []):
        lines.append(f"{item['name']} | {item['size']} bytes | {item['modified']}")
    return PlainTextResponse("\n".join(lines), headers={"Content-Disposition": 'attachment; filename="geo-silhouette-diagnostics.txt"'})


@app.post("/api/cancel")
def cancel():
    global process
    pid = int(state.get("active_pid") or 0)
    stopped = False
    if process is not None and process.poll() is None:
        process.terminate()
        stopped = True
    elif pid and _pid_matches_job(pid, _load_json(OUTPUT / f"job_{state.get('job_id')}" / "job.json", {}) or {}, OUTPUT / f"job_{state.get('job_id')}" ):
        try:
            if psutil is not None:
                psutil.Process(pid).terminate()
            else:
                os.kill(pid, 15)
            stopped = True
        except Exception:
            stopped = False
    if stopped:
        if current_pause_file is not None:
            current_pause_file.unlink(missing_ok=True)
        with lock:
            state["message"] = "Cancellation requested. The engine is stopping…"
            state["status"] = "stopping"
            state["stage"] = "stopping"
        if state.get("job_id"):
            _save_job(OUTPUT / f"job_{state['job_id']}", status="cancelled", stage="stopping",
                      cancel_requested=True, message="Cancellation requested.")
        return {"cancelled": True}
    return {"cancelled": False, "message": "No active render."}


@app.delete("/api/queue")
def clear_render_queue():
    with lock:
        removed = len(render_queue)
        for item in render_queue:
            _save_job(item["job_dir"], status="cancelled", stage="cancelled", finished=time.time(),
                      message="Removed from the render queue before starting.")
            shutil.rmtree(item["job_dir"], ignore_errors=True)
        render_queue.clear()
        state["queued_jobs"] = []
    return {"removed": removed}


@app.get("/api/cache")
def cache_status():
    cache_dir = ENGINE / "cache"
    total_bytes = 0
    file_count = 0
    if cache_dir.is_dir():
        for root, _, files in os.walk(cache_dir):
            for filename in files:
                path = Path(root) / filename
                try:
                    total_bytes += path.stat().st_size
                    file_count += 1
                except OSError:
                    continue
    return {"exists": cache_dir.is_dir(), "bytes": total_bytes, "files": file_count,
            "running": bool(state.get("running")), "path": "engine/cache"}


@app.delete("/api/cache")
def clear_cache():
    with lock:
        if state.get("running") or render_queue:
            raise HTTPException(409, "Finish or clear queued renders before clearing imagery caches.")
    cache_dir = ENGINE / "cache"
    if cache_dir.is_dir():
        try:
            shutil.rmtree(cache_dir)
        except OSError as exc:
            raise HTTPException(409, f"Could not fully clear the engine cache because a file is in use or access was denied: {exc}. Close other Geo-Silhouette processes and retry.")
    return {"cleared": True, "message": "Engine cache cleared. Satellite and country data will be downloaded or rebuilt when next needed."}


@app.get("/api/output/{name}")
def get_output(name: str):
    if Path(name).name != name:
        raise HTTPException(400, "Invalid output filename.")
    path = OUTPUT / name
    if not path.is_file() or path.suffix.lower() not in ALLOWED_OUTPUT:
        raise HTTPException(404, "Output not found.")
    return FileResponse(path, filename=path.name)


@app.get("/api/output-stream/{name}")
def stream_output(name: str):
    if Path(name).name != name:
        raise HTTPException(400, "Invalid output filename.")
    path = OUTPUT / name
    if not path.is_file() or path.suffix.lower() != ".mp4":
        raise HTTPException(404, "Video output not found.")
    return FileResponse(path, media_type="video/mp4")


@app.delete("/api/output/{name}")
def delete_output(name: str):
    if Path(name).name != name:
        raise HTTPException(400, "Invalid output filename.")
    path = OUTPUT / name
    if not path.is_file():
        raise HTTPException(404, "Output not found.")
    path.unlink()
    return {"deleted": True}
