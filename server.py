from __future__ import annotations

import json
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
from pydantic import BaseModel, Field, field_validator

try:
    import psutil
except ImportError:  # resource gauges are optional if psutil is unavailable
    psutil = None

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
WORK = ROOT / "work"
INPUT = WORK / "input"
OUTPUT = WORK / "output"
PROJECTS = WORK / "projects"
PRESETS = WORK / "presets"
ENGINE = ROOT / "geo-silhouette"
SETTINGS_FILE = WORK / "studio_settings.json"
for folder in (INPUT, OUTPUT, PROJECTS, PRESETS):
    folder.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="Geo-Silhouette Studio V3", version="3.0.0")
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
}

ALLOWED_VIDEO = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v"}
ALLOWED_OUTPUT = {".mp4", ".png", ".jpg", ".jpeg", ".webp", ".zip"}
ISO3_RE = re.compile(r"^[A-Z]{3}$")


class RenderSettings(BaseModel):
    country: str = Field(default="LKA", min_length=3, max_length=3)
    countries: list[str] = Field(default_factory=list, max_length=4)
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
    title: str = Field(default="GEO SILHOUETTE", max_length=48)
    single_frame: bool = False
    no_audio: bool = False
    video_codec: str = "h264"
    video_crf: int = Field(default=18, ge=14, le=35)
    video_preset: str = "medium"
    audio_bitrate: str = "192k"
    audio_offset_ms: float = Field(default=0.0, ge=-5000, le=5000)
    sample_fps: float = Field(default=0, ge=0, le=120)
    export_fps: float = Field(default=0, ge=0, le=120)

    @field_validator("country")
    @classmethod
    def validate_country(cls, value: str) -> str:
        value = value.strip().upper()
        if not ISO3_RE.fullmatch(value):
            raise ValueError("Country must be a three-letter ISO code, such as LKA or JPN.")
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


def _json_write_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        try:
            with path.open("r", encoding="utf-8") as previous:
                json.load(previous)
            backup_temp = path.with_name(path.name + f".{uuid.uuid4().hex}.bak.tmp")
            shutil.copy2(path, backup_temp)
            os.replace(backup_temp, path.with_suffix(path.suffix + ".bak"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            # Never replace a known-good backup with a corrupt current file.
            pass
    temp = path.with_name(path.name + f".{uuid.uuid4().hex}.tmp")
    try:
        with temp.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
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
            _append_log(f"Recovered {path.name} from its last valid backup.")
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
    patched = (ENGINE / ".studio_v3_patched").is_file()
    videos = sorted((p for p in INPUT.glob("source.*") if p.is_file()), key=lambda p: p.stat().st_mtime, reverse=True)
    return {
        "ok": True, "studio_version": "3.0.0", "engine_installed": engine_ok,
        "engine_patched": patched, "journey_module": journey_ok,
        "python": sys.version.split()[0], "ffmpeg": shutil.which("ffmpeg"),
        "ffprobe": shutil.which("ffprobe"), "cpu_threads": os.cpu_count() or 1,
        "input_video": videos[0].name if videos else None,
    }


@app.get("/api/status")
def get_status():
    with lock:
        result = dict(state)
    result["outputs"] = _output_records(OUTPUT)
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
        os.replace(temp, target)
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
    selected = settings.countries or [settings.country]
    primary = selected[0]
    cmd = [sys.executable, str(engine_main), "--video", str(video.resolve()),
           "--country", primary, "--binarize", settings.binarize,
           "--mode", settings.mode, "--frame", str(settings.frame),
           "--num-frames", "1" if settings.single_frame else str(settings.num_frames),
           "--out-dir", str(out_dir.resolve()), "--output", str(output_file.resolve())]
    if len(selected) > 1:
        cmd += ["--countries", ",".join(selected)]
    if settings.mode == "grid":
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
        "created": job["created"],
    }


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
            "performance": settings.performance, "grid_style": settings.grid_style,
            "can_pause": True, "command": cmd,
            "queued_jobs": [_render_job_summary(item) for item in render_queue],
        })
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
        # Start while holding the re-entrant lock so a new request cannot race
        # into the idle gap between queue-pop and next-job activation.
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
    if settings.mode == "single" and (not settings.single_frame or settings.country != "VNM" or len(settings.countries) > 1):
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
        "source_video": source.name, "source_fps": source_fps,
        "sample_fps": effective_sample_fps, "created": created,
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
            state["queued_jobs"] = [_render_job_summary(item) for item in render_queue]
            position = len(render_queue)
            _append_log(f"Queued render {job_id} at position {position} (input snapshot saved).")
            return {"started": False, "queued": True, "position": position, "job_id": job_id}
        _activate_render_job(job)
    return {"started": True, "queued": False, "job_id": job_id}


def run_process(cmd: list[str], settings: RenderSettings, job_dir: Path, render_file: Path) -> None:
    global process, current_pause_file
    started = time.monotonic()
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
        current_pause_file = pause_file
        env["GEO_SILHOUETTE_PAUSE_FILE"] = str(pause_file)
        _append_log(f"V3 job started · {len(selected)} country/countries · {threads} native threads")
        _append_log("Countries: " + ", ".join(selected))
        with lock:
            state["status"] = "running"
            state["stage"] = "rendering"
            state["message"] = "Rendering satellite imagery…"
        process = subprocess.Popen(
            cmd, cwd=ENGINE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1, errors="replace", env=env,
        )
        frame_re = re.compile(r"Frame\s+(\d+):")
        job_meta = _load_json(job_dir / "job.json", {}) or {}
        source_rate = float(job_meta.get("source_fps") or 30.0)
        sampled_rate = float(job_meta.get("sample_fps") or source_rate)
        frame_stride = max(1.0, source_rate / max(sampled_rate, 0.1))
        for raw in process.stdout or []:
            line = raw.rstrip()
            if not line:
                continue
            _append_log(line)
            low = line.lower()
            if "tilebank" in low or "patches" in low:
                with lock:
                    state["stage"] = "imagery"
            if "mux video" in low or "ffmpeg" in low or "saved video" in low:
                with lock:
                    state["stage"] = "encoding"
            match = frame_re.search(line)
            if match and not settings.single_frame:
                frame_index = int(match.group(1))
                # Engine log frame numbers are source-frame indices. Convert to
                # sampled-output indices when source sampling FPS is reduced.
                sampled_done = round((frame_index - settings.frame) / frame_stride) + 1
                done = min(settings.num_frames, max(0, sampled_done))
                elapsed = max(0.01, time.monotonic() - started)
                rate = done / elapsed
                remaining = max(0, settings.num_frames - done)
                with lock:
                    state["frames_done"] = done
                    state["progress"] = min(99, int(done / settings.num_frames * 100))
                    state["render_fps"] = round(rate, 2)
                    state["eta_seconds"] = round(remaining / rate, 1) if rate > 0 else None
                    state["stage"] = "rendering"
        code = process.wait()
        duration = time.monotonic() - started
        # Preserve rendered PNGs even when FFmpeg encoding fails. This makes a
        # failed mux recoverable without repeating expensive satellite matching.
        frame_dir = job_dir / "frames"
        frame_images = sorted(frame_dir.glob("frame_*.png")) if frame_dir.is_dir() else []
        if frame_images:
            frame_archive = OUTPUT / f"{job_dir.name}_frames.zip"
            with zipfile.ZipFile(frame_archive, "w", compression=zipfile.ZIP_STORED) as archive:
                for frame_path in frame_images:
                    archive.write(frame_path, arcname=frame_path.name)
                audio_track = frame_dir / "source_audio.m4a"
                if audio_track.is_file():
                    archive.write(audio_track, arcname="source_audio.m4a")
                job_metadata_path = job_dir / "job.json"
                if job_metadata_path.is_file():
                    archive.write(job_metadata_path, arcname="job.json")
            _append_log(f"Preserved {len(frame_images)} frames and available audio/metadata: {frame_archive.name}")
        if code == 0 and render_file.is_file():
            dest = OUTPUT / (f"{job_dir.name}_{render_file.name}")
            shutil.copy2(render_file, dest)
            silhouette = job_dir / "silhouette.png"
            if silhouette.is_file():
                preview_dest = OUTPUT / f"{job_dir.name}_silhouette.png"
                shutil.copy2(silhouette, preview_dest)
        else:
            dest = None
        with lock:
            state["return_code"] = code
            state["progress"] = 100 if code == 0 else state.get("progress", 0)
            state["frames_done"] = state["frames_total"] if code == 0 else state.get("frames_done", 0)
            state["eta_seconds"] = 0 if code == 0 else None
            state["running"] = False
            state["status"] = "complete" if code == 0 else "error"
            state["stage"] = "complete" if code == 0 else "error"
            state["message"] = (f"Render complete in {duration:.1f}s." if code == 0
                                 else f"Render stopped with exit code {code}. Check the console output.")
            state["finished"] = time.time()
        if code == 0 and dest is None:
            _append_log("WARNING: Engine exited successfully but the expected output file was not found.")
    except Exception as exc:
        _append_log(f"Studio error: {exc}")
        with lock:
            state["running"] = False
            state["status"] = "error"
            state["stage"] = "error"
            state["message"] = str(exc)
            state["finished"] = time.time()
    finally:
        if current_pause_file is not None:
            current_pause_file.unlink(missing_ok=True)
        current_pause_file = None
        process = None
        for source_copy in job_dir.glob("source.*"):
            source_copy.unlink(missing_ok=True)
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
        command = [ffmpeg, "-y", "-i", str(source), "-map", "0:v:0", "-map", "0:a?",
                   "-c:v", codec, "-crf", str(payload.video_crf), "-preset", payload.video_preset,
                   "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart"]
        if codec == "libx265":
            command += ["-tag:v", "hvc1"]
        command.append(str(target))
        with lock:
            state.update(status="running", stage="encoding", message="Re-encoding existing video…", command=command,
                          logs=state.get("logs", [])[-100:], progress=0, frames_done=0, frames_total=0,
                          started=time.time(), finished=None, return_code=None)
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   text=True, bufsize=1, errors="replace")
        for line in process.stdout or []:
            _append_log(line.rstrip())
        code = process.wait()
        with lock:
            state.update(running=False, status="complete" if code == 0 else "error",
                         stage="complete" if code == 0 else "error", progress=100 if code == 0 else 0,
                         message=f"Re-encode complete: {target.name}" if code == 0 else f"FFmpeg re-encode failed with exit code {code}.",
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
            output_fps = float(settings.get("export_fps") or source_fps)
            start_frame = max(0, int(settings.get("frame", 0)))
            audio_path = frames_dir / "source_audio.m4a"
            use_audio = audio_path.is_file() and not (payload.no_audio or settings.get("no_audio", False))
            audio_offset_ms = (payload.audio_offset_ms if payload.audio_offset_ms is not None
                               else float(settings.get("audio_offset_ms", 0.0)))
            target = OUTPUT / f"{job_dir.name}_rebuilt_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.mp4"
            command = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-framerate", str(sample_fps),
                       "-start_number", "0", "-i", str(frame_pattern)]
            if use_audio:
                if audio_offset_ms:
                    command += ["-itsoffset", f"{audio_offset_ms / 1000.0:.6f}"]
                command += ["-ss", f"{start_frame / source_fps:.6f}", "-i", str(audio_path),
                            "-map", "0:v:0", "-map", "1:a:0", "-c:a", "copy", "-shortest"]
            else:
                command += ["-map", "0:v:0"]
            if output_fps > 0:
                command += ["-vf", f"fps={output_fps:g}"]
            codec = "libx265" if payload.video_codec == "h265" else "libx264"
            command += ["-c:v", codec, "-preset", payload.video_preset, "-pix_fmt", "yuv420p",
                        "-crf", str(payload.video_crf)]
            if codec == "libx265":
                command += ["-tag:v", "hvc1"]
            command += ["-movflags", "+faststart", str(target)]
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
            with lock:
                state.update(running=False, status="complete" if code == 0 else "error",
                             stage="complete" if code == 0 else "error", progress=100 if code == 0 else 0,
                             message=f"MP4 rebuilt from retained frames: {target.name}" if code == 0 else
                                     f"Frame-to-video rebuild failed with FFmpeg exit code {code}.",
                             return_code=code, finished=time.time(), eta_seconds=0 if code == 0 else None)
            if code != 0:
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
        "Geo-Silhouette Studio V3 diagnostics",
        f"Generated: {datetime.now().astimezone().isoformat()}",
        "",
        "[Environment]",
        f"Python: {health_data['python']}",
        f"Platform: {sys.platform}",
        f"CPU threads: {health_data['cpu_threads']}",
        f"FFmpeg: {health_data['ffmpeg'] or 'NOT FOUND'}",
        f"FFprobe: {health_data['ffprobe'] or 'NOT FOUND'}",
        f"Engine installed: {health_data['engine_installed']}",
        f"Engine patched: {health_data['engine_patched']}",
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
    if process and process.poll() is None:
        process.terminate()
        if current_pause_file is not None:
            current_pause_file.unlink(missing_ok=True)
        with lock:
            state["message"] = "Cancellation requested. The engine is stopping…"
            state["status"] = "stopping"
            state["stage"] = "stopping"
        return {"cancelled": True}
    return {"cancelled": False, "message": "No active render."}


@app.delete("/api/queue")
def clear_render_queue():
    with lock:
        removed = len(render_queue)
        for item in render_queue:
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
            "running": bool(state.get("running")), "path": "geo-silhouette/cache"}


@app.delete("/api/cache")
def clear_cache():
    with lock:
        if state.get("running") or render_queue:
            raise HTTPException(409, "Finish or clear queued renders before clearing imagery caches.")
    cache_dir = ENGINE / "cache"
    if cache_dir.is_dir():
        shutil.rmtree(cache_dir)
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
