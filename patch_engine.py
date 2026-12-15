from __future__ import annotations

"""Apply V3 patches, including Windows-safe Esri tile-cache concurrency and recovery.

The upstream engine is downloaded by SETUP.bat. This patcher intentionally
checks known source patterns before editing so upstream changes fail loudly
instead of leaving a half-patched engine.
"""

import ast
import os
import re
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path

MARKER = ".studio_v3_patched"

JOURNEY_SOURCE = r'''"""Crash-safe journey statistics and persistence for Geo-Silhouette Studio V3."""
from __future__ import annotations

import json
import math
import os
import shutil
import time
from pathlib import Path

START_POINT = (21.0285, 105.8542)


def haversine_km(lat1, lon1, lat2, lon2):
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(max(0.0, min(1.0, a))))


def _default_data():
    return {"frames": {}}


def _validated_data(data):
    if not isinstance(data, dict) or not isinstance(data.get("frames"), dict):
        raise ValueError("journey JSON does not contain a frames object")
    clean = {}
    for key, record in data["frames"].items():
        try:
            frame_key = str(int(key))
            if int(frame_key) < 0 or not isinstance(record, dict):
                continue
            lat, lon = float(record["lat"]), float(record["lon"])
            if not (math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
                continue
            provinces = record.get("provinces", [])
            if not isinstance(provinces, list):
                provinces = []
            photos = max(0, int(record.get("photos", 1)))
            iou = record.get("iou")
            iou = None if iou is None else float(iou)
            if iou is not None and not math.isfinite(iou):
                iou = None
            clean[frame_key] = {"lat": lat, "lon": lon, "provinces": provinces,
                                "photos": photos, "iou": iou}
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    result = dict(data)
    result["frames"] = clean
    return result


def _backup_corrupt_file(path):
    stamp = time.strftime("%Y%m%d_%H%M%S")
    backup = path.with_name(path.name + f".corrupt_{stamp}")
    try:
        shutil.copy2(path, backup)
        print(f"[journey] WARNING: invalid journey history preserved as {backup.name}")
    except OSError as exc:
        print(f"[journey] WARNING: could not preserve damaged history: {exc}")


def load_journey(path):
    path = Path(path)
    if not path.exists():
        return _default_data()
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        return _validated_data(data)
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        print(f"[journey] WARNING: journey history is damaged ({exc}). Attempting backup recovery.")
        _backup_corrupt_file(path)
        backup = path.with_name(path.name + ".bak")
        if backup.is_file():
            try:
                with backup.open("r", encoding="utf-8") as handle:
                    data = json.load(handle)
                data = _validated_data(data)
                print("[journey] Recovered journey history from the last valid backup.")
                return data
            except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
                pass
        print("[journey] No valid backup found. Starting a fresh journey history; rendering will continue.")
        return _default_data()


def _atomic_save(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    backup = path.with_name(path.name + ".bak")
    if path.is_file():
        try:
            with path.open("r", encoding="utf-8") as handle:
                current = json.load(handle)
            _validated_data(current)
            shutil.copy2(path, backup)
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
            pass
    temp = path.with_name(path.name + f".{os.getpid()}.tmp")
    try:
        with temp.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(data, handle, ensure_ascii=False, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass


def update_journey(path, frame_idx, lat, lon, provinces, photos=4, iou=None):
    data = load_journey(path)
    data.setdefault("frames", {})[str(frame_idx)] = {
        "lat": float(lat), "lon": float(lon), "provinces": list(provinces),
        "photos": int(photos), "iou": None if iou is None else float(iou),
    }
    _atomic_save(path, data)
    return journey_stats(data, frame_idx)


def journey_stats(data, upto_frame):
    frames = sorted((int(k), v) for k, v in data.get("frames", {}).items()
                    if str(k).lstrip("-").isdigit() and int(k) <= upto_frame)
    km, prev = 0.0, START_POINT
    visited, photos = set(), 0
    for _, frame in frames:
        km += haversine_km(prev[0], prev[1], frame["lat"], frame["lon"])
        prev = (frame["lat"], frame["lon"])
        visited.update(frame.get("provinces", []))
        photos += frame.get("photos", 1)
    return {"km": km, "provinces_visited": len(visited), "visited": sorted(visited),
            "photos": photos, "frames": len(frames)}
'''

MULTI_BANK_SOURCE = r'''

class MultiCountryTileBank(VietnamTileBank):
    """Combined descriptor bank for several ISO-3 countries.

    Each country keeps its own upstream cache. The merged descriptor arrays
    let every grid cell select from the complete selected-country set.
    """
    def __init__(self, countries):
        codes = []
        for code in countries:
            value = str(code).strip().upper()
            if len(value) == 3 and value.isalpha() and value not in codes:
                codes.append(value)
        if not codes:
            raise ValueError("MultiCountryTileBank requires at least one ISO-3 country code")
        if len(codes) > 4:
            raise ValueError("Select no more than four countries per render to limit memory use")
        if len(codes) == 1:
            super().__init__(country=codes[0])
            for item in self.meta:
                item.setdefault("country", codes[0])
            self.countries = codes
            return
        banks = [(code, VietnamTileBank(country=code)) for code in codes]
        self.country = codes[0]
        self.countries = codes
        self.zoom_levels = banks[0][1].zoom_levels
        self.n_angles = banks[0][1].n_angles
        self.descriptors = np.concatenate([bank.descriptors for _, bank in banks], axis=0).astype(np.float32, copy=False)
        self.desc_bits = np.concatenate([bank.desc_bits for _, bank in banks], axis=0).astype(np.uint8, copy=False)
        self.meta = []
        for code, bank in banks:
            for item in bank.meta:
                merged = dict(item)
                merged["country"] = code
                self.meta.append(merged)
        self.land_grid = None
        self.bbox = None
        self._index_pure_tiles()
'''


def replace_once(text: str, old: str, new: str, label: str) -> str:
    count = text.count(old)
    if count != 1:
        raise RuntimeError(f"Could not safely patch {label}: expected one source match, found {count}.")
    return text.replace(old, new, 1)


def replace_once_regex(text: str, pattern: str, replacement: str, label: str) -> str:
    matches = list(re.finditer(pattern, text, flags=re.MULTILINE))
    if len(matches) != 1:
        raise RuntimeError(
            f"Could not safely patch {label}: expected one source match, found {len(matches)}."
        )
    return re.sub(pattern, replacement, text, count=1, flags=re.MULTILINE)


def patch_journey(engine: Path) -> None:
    path = engine / "journey.py"
    if not path.is_file():
        raise RuntimeError("Upstream journey.py is missing.")
    backup = path.with_suffix(".py.pre-v3")
    if not backup.exists():
        shutil.copy2(path, backup)
    path.write_text(JOURNEY_SOURCE, encoding="utf-8", newline="\n")


def patch_audio_video(engine: Path) -> None:
    path = engine / "audio_video.py"
    text = path.read_text(encoding="utf-8")
    if "studio_v3_encoding" in text:
        return
    old_extract_sig = 'def extract_audio_from_video(video_path, out_audio_path):'
    new_extract_sig = 'def extract_audio_from_video(video_path, out_audio_path, audio_bitrate="192k"):'
    text = replace_once(text, old_extract_sig, new_extract_sig, "audio extraction signature")
    old_fallback = 'base + ["-c:a", "aac", "-b:a", "192k", out_audio_path]'
    new_fallback = 'base + ["-c:a", "aac", "-b:a", str(audio_bitrate), out_audio_path]'
    text = replace_once(text, old_fallback, new_fallback, "audio fallback bitrate")
    old_no_audio = """        if res.returncode != 0:
            raise RuntimeError(f"ffmpeg audio extraction failed:\n{res.stderr[-800:]}")"""
    new_no_audio = """        if res.returncode != 0:
            error_text = (res.stderr or "").lower()
            if any(marker in error_text for marker in ("matches no streams", "does not contain any stream", "no audio stream")):
                try:
                    if os.path.exists(out_audio_path):
                        os.remove(out_audio_path)
                except OSError:
                    pass
                return False
            raise RuntimeError(f"ffmpeg audio extraction failed:\n{res.stderr[-800:]}")"""
    text = replace_once(text, old_no_audio, new_no_audio, "silent-video audio fallback")
    old_sig = 'def mux_frames_with_audio(frame_pattern, audio_path, out_video_path, fps=30, start_number=0, audio_offset_s=0.0):'
    new_sig = '''def mux_frames_with_audio(frame_pattern, audio_path, out_video_path, fps=30, start_number=0,
                          audio_offset_s=0.0, video_codec="h264", video_crf=18,
                          video_preset="medium", audio_bitrate="192k", output_fps=None,
                          audio_offset_ms=0.0):'''
    text = replace_once(text, old_sig, new_sig, "audio/video function signature")
    old_audio = '''    if audio_path and os.path.exists(audio_path):
        if audio_offset_s:
            cmd += ["-ss", f"{audio_offset_s:.3f}"]
        cmd += ["-i", audio_path, "-map", "0:v:0", "-map", "1:a:0", "-c:a", "aac", "-b:a", "192k", "-shortest"]'''
    new_audio = '''    if audio_path and os.path.exists(audio_path):
        # Positive offsets delay the soundtrack; negative offsets advance it.
        if audio_offset_ms:
            cmd += ["-itsoffset", f"{float(audio_offset_ms) / 1000.0:.6f}"]
        if audio_offset_s:
            cmd += ["-ss", f"{audio_offset_s:.3f}"]
        # Audio was stream-copied when compatible or AAC-encoded once as fallback.
        # Copy it into the final MP4 to avoid an unnecessary second lossy encode.
        cmd += ["-i", audio_path, "-map", "0:v:0", "-map", "1:a:0", "-c:a", "copy", "-shortest"]'''
    text = replace_once(text, old_audio, new_audio, "lossless final audio mux")
    old_cmd = '''    cmd += ["-c:v", "libx264", "-preset", "medium", "-pix_fmt", "yuv420p", "-crf", "18",
            "-movflags", "+faststart", out_video_path]'''
    new_cmd = '''    # studio_v3_encoding: preserve source timing, optionally convert output FPS.
    if output_fps and float(output_fps) > 0:
        cmd += ["-vf", f"fps={float(output_fps):g}"]
    codec = "libx265" if str(video_codec).lower() in ("h265", "hevc") else "libx264"
    cmd += ["-c:v", codec, "-preset", str(video_preset), "-pix_fmt", "yuv420p",
            "-crf", str(int(video_crf))]
    if codec == "libx265":
        cmd += ["-tag:v", "hvc1"]
    cmd += ["-movflags", "+faststart", out_video_path]'''
    text = replace_once(text, old_cmd, new_cmd, "FFmpeg encoder options")
    backup = path.with_suffix(".py.pre-v3")
    if not backup.exists():
        shutil.copy2(path, backup)
    path.write_text(text, encoding="utf-8", newline="\n")



def patch_windows_tile_cache(text: str) -> str:
    # Serialize reads/writes for a given tile and tolerate temporary Windows locks.
    if "_STUDIO_TILE_CACHE_LOCKS" in text:
        return text

    if "import threading" not in text:
        text = replace_once(
            text, "import tempfile", "import tempfile\nimport threading\nimport time",
            "Windows-safe tile-cache synchronization imports",
        )
    elif "import time" not in text:
        text = replace_once(
            text, "import tempfile", "import tempfile\nimport time",
            "Windows-safe tile-cache retry import",
        )

    replacement = r'''_STUDIO_TILE_CACHE_LOCKS = {}
_STUDIO_TILE_CACHE_LOCKS_GUARD = threading.Lock()


def _studio_tile_cache_lock(path):
    key = os.path.normcase(os.path.abspath(path))
    with _STUDIO_TILE_CACHE_LOCKS_GUARD:
        return _STUDIO_TILE_CACHE_LOCKS.setdefault(key, threading.Lock())


def _studio_read_cached_tile(path):
    try:
        with Image.open(path) as image_file:
            return np.array(image_file.convert("RGB"))
    except (OSError, ValueError):
        return None


def fetch_esri_tile(z, x, y):
    # Per-tile locking prevents another worker replacing a JPEG while it is open.
    # Transient external locks (for example, antivirus scanning) are retried.
    # If caching remains blocked, use the downloaded image in memory and continue.
    os.makedirs(TILE_CACHE_DIR, exist_ok=True)
    path = os.path.join(TILE_CACHE_DIR, f"{z}_{x}_{y}.jpg")
    lock = _studio_tile_cache_lock(path)

    with lock:
        cached = _studio_read_cached_tile(path) if os.path.isfile(path) else None
        if cached is not None:
            return cached

        if os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                pass

        url = f"https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
        response = _SESSION.get(url, timeout=15)
        response.raise_for_status()
        with Image.open(BytesIO(response.content)) as image_file:
            rgb = np.array(image_file.convert("RGB"))

        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(
                dir=TILE_CACHE_DIR,
                prefix=f".{z}_{x}_{y}_",
                suffix=".tmp",
                delete=False,
            ) as tmp:
                tmp.write(response.content)
                tmp.flush()
                temp_path = tmp.name

            for attempt in range(6):
                try:
                    os.replace(temp_path, path)
                    temp_path = None
                    break
                except PermissionError:
                    cached = _studio_read_cached_tile(path) if os.path.isfile(path) else None
                    if cached is not None:
                        return cached
                    if attempt < 5:
                        time.sleep(0.05 * (2 ** attempt))
                    else:
                        print(
                            f"[tile-cache] WARNING: Windows denied cache replacement for "
                            f"{os.path.basename(path)} after retries; using downloaded tile without caching."
                        )
                        return rgb
            return rgb
        finally:
            if temp_path:
                try:
                    os.remove(temp_path)
                except OSError:
                    pass
'''

    pattern = r'(?ms)^def fetch_esri_tile\(z, x, y\):\n.*?(?=^def _harmonize_tile_contrast\()'
    text = replace_once_regex(
        text, pattern, replacement + "\n\n", "Windows-safe Esri tile-cache writer"
    )
    return text

def patch_tile_bank(engine: Path) -> None:
    path = engine / "tile_bank.py"
    text = path.read_text(encoding="utf-8")
    if "class MultiCountryTileBank" not in text:
        # Upstream source may contain a blank line between these statements.
        # Match the code structure, not one exact whitespace layout.
        mask_anchor = (
            r'(?m)^(?P<indent>[ \t]*)land_grid, _, _, bbox = '
            r'build_coarse_country_mask\(country\)[ \t]*\n'
            r'(?:[ \t]*\n)*'
            r'(?P=indent)def render_one\(tile\):'
        )
        mask_replacement = (
            r'\g<indent>mask_cache = {}\n'
            r'\g<indent>def get_country_mask(code):\n'
            r'\g<indent>    code = str(code or country).upper()\n'
            r'\g<indent>    if code not in mask_cache:\n'
            r'\g<indent>        land, _, _, bounds = build_coarse_country_mask(code)\n'
            r'\g<indent>        mask_cache[code] = (land, bounds)\n'
            r'\g<indent>    return mask_cache[code]\n\n'
            r'\g<indent>def render_one(tile):'
        )
        text = replace_once_regex(
            text, mask_anchor, mask_replacement,
            "per-country imagery harmonization setup",
        )

        tile_mask = (
            r'(?m)^(?P<indent>[ \t]*)tb = tile_to_lonlat_bounds\('
            r'tile\["x"\], tile\["y"\], tile\["z"\]\)[ \t]*\n'
            r'(?:[ \t]*\n)*'
            r'(?P=indent)lp = _sample_mercator_mask\('
            r'land_grid, bbox, tb, size=128\)'
        )
        tile_mask_replacement = (
            r'\g<indent>tile_country = tile.get("country", country)\n'
            r'\g<indent>land_grid, bbox = get_country_mask(tile_country)\n'
            r'\g<indent>tb = tile_to_lonlat_bounds(tile["x"], tile["y"], tile["z"])\n'
            r'\g<indent>lp = _sample_mercator_mask(land_grid, bbox, tb, size=128)'
        )
        text = replace_once_regex(
            text, tile_mask, tile_mask_replacement,
            "per-country tile mask lookup",
        )
        old_workers = "with ThreadPoolExecutor(max_workers=12) as ex:"
        new_workers = "with ThreadPoolExecutor(max_workers=max(1, int(os.environ.get('GEO_SILHOUETTE_WORKERS', '12')))) as ex:"
        text = replace_once(text, old_workers, new_workers, "tile-fetch worker limit")
        text += MULTI_BANK_SOURCE
    text = patch_windows_tile_cache(text)
    backup = path.with_suffix(".py.pre-v3")
    if not backup.exists():
        shutil.copy2(path, backup)
    path.write_text(text, encoding="utf-8", newline="\n")


def patch_main(engine: Path) -> None:
    path = engine / "main.py"
    text = path.read_text(encoding="utf-8")
    if "--countries" in text and "studio_v3_export" in text and "--sample-fps" in text:
        return
    old_import = 'from tile_bank import VietnamTileBank, compose_tile_grid_rgb'
    new_import = 'from tile_bank import VietnamTileBank, MultiCountryTileBank, compose_tile_grid_rgb'
    text = replace_once(text, old_import, new_import, "tile-bank import")

    old_bank = '        bank = VietnamTileBank(country=country)'
    new_bank = '''        selected_countries = getattr(args, "countries", None) or [country]
        bank = (MultiCountryTileBank(countries=selected_countries) if len(selected_countries) > 1
                else VietnamTileBank(country=selected_countries[0]))'''
    text = replace_once(text, old_bank, new_bank, "tile-bank construction")

    old_grid = 'p.add_argument("--grid-size", type=int, choices=[2, 4, 8], default=None, help="Force uniform 2x2/4x4/8x8 (default: adaptive Quadtree)")'
    new_grid = 'p.add_argument("--grid-size", type=int, choices=[4, 8, 16], default=None, help="Force uniform 4x4/8x8/16x16 grid")'
    text = replace_once(text, old_grid, new_grid, "normal grid density options")
    old_depth = 'p.add_argument("--max-depth", type=int, choices=[1, 2, 3], default=3, help="Quadtree max depth (1=2x2, 2=4x4, 3=8x8)")'
    new_depth = 'p.add_argument("--max-depth", type=int, choices=[2, 3, 4], default=4, help="Adaptive maximum grid density (2=4x4, 3=8x8, 4=16x16)")'
    text = replace_once(text, old_depth, new_depth, "adaptive depth options")

    anchor = '    p.add_argument("--country", default="VNM", help="ISO-3 country code (e.g. VNM, JPN, KOR, THA, IDN, ITA, GBR, FRA, USA)")'
    additions = anchor + '''
    p.add_argument("--countries", default=None, type=lambda value: [x.strip().upper() for x in value.split(",") if x.strip()], help="Comma-separated ISO-3 tile source countries (up to four in Studio V3)")
    p.add_argument("--video-codec", choices=["h264", "h265"], default="h264")
    p.add_argument("--video-crf", type=int, default=18)
    p.add_argument("--video-preset", choices=["ultrafast", "fast", "medium", "slow", "veryslow"], default="medium")
    p.add_argument("--audio-bitrate", default="192k")
    p.add_argument("--audio-offset-ms", type=float, default=0.0, help="Shift extracted soundtrack in milliseconds; positive delays, negative advances")
    p.add_argument("--sample-fps", type=float, default=0.0, help="Source sampling rate; zero samples every source frame")
    p.add_argument("--export-fps", type=float, default=0.0, help="Output playback FPS; zero preserves source timing")
    p.add_argument("--split-accuracy", type=float, default=0.965, help="Adaptive split threshold for whole-cell matching accuracy")
    p.add_argument("--split-edge-accuracy", type=float, default=0.90, help="Adaptive split threshold for silhouette-edge matching accuracy")
    p.add_argument("--uniform-contour", action="store_true", help="Force all non-flat silhouette cells to maximum adaptive density")'''
    text = replace_once(text, anchor, additions, "country and V3 render options")

    old_range = '''        count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if count and args.frame + args.num_frames > count:
            raise ValueError(f"Requested clip exceeds {count} frames")'''
    new_range = '''        count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        source_fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        sample_fps = min(source_fps, args.sample_fps) if args.sample_fps > 0 else source_fps
        frame_step = max(1.0, source_fps / max(sample_fps, 0.1))
        last_requested = int(round(args.frame + (args.num_frames - 1) * frame_step))
        if count and last_requested >= count:
            raise ValueError(f"Requested final source frame {last_requested} exceeds video length ({count} frames)")'''
    text = replace_once(text, old_range, new_range, "sampling-aware source range validation")

    old_prep = '''    audio_path = None
    if args.num_frames > 1 and not args.no_audio:
        path = os.path.join(frames_dir, "source_audio.m4a")
        if extract_audio_from_video(args.video, path):
            audio_path = path

    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    cap.set(cv2.CAP_PROP_POS_FRAMES, args.frame)
    journey_path = os.path.join(frames_dir, "journey.json")'''
    new_prep = '''    audio_path = None
    source_fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    sample_fps = min(source_fps, args.sample_fps) if args.sample_fps > 0 else source_fps
    frame_step = max(1.0, source_fps / max(sample_fps, 0.1))
    if args.num_frames > 1 and not args.no_audio:
        path = os.path.join(frames_dir, "source_audio.m4a")
        if extract_audio_from_video(args.video, path, audio_bitrate=args.audio_bitrate):
            audio_path = path
    cap.set(cv2.CAP_PROP_POS_FRAMES, args.frame)
    journey_path = os.path.join(frames_dir, "journey.json")'''
    text = replace_once(text, old_prep, new_prep, "source sampling and audio extraction")

    old_loop = '''    for i in range(args.num_frames):
        ok, frame = cap.read()
        if not ok:
            raise RuntimeError(f"Failed to read frame {args.frame+i}")
        fidx = args.frame + i'''
    new_loop = '''    pause_file = os.environ.get("GEO_SILHOUETTE_PAUSE_FILE")
    for i in range(args.num_frames):
        while pause_file and os.path.exists(pause_file):
            time.sleep(0.25)
        fidx = int(round(args.frame + i * frame_step))
        # Sequential decoding is faster when every source frame is used.
        if frame_step > 1.00001:
            cap.set(cv2.CAP_PROP_POS_FRAMES, fidx)
        else:
            fidx = args.frame + i
        ok, frame = cap.read()
        if not ok:
            raise RuntimeError(f"Failed to read frame {fidx}")'''
    text = replace_once(text, old_loop, new_loop, "source frame sampling loop")

    old_contour = '''                uniform_contour=True,
                prev_tiles=prev_tiles,'''
    new_contour = '''                uniform_contour=args.uniform_contour,
                split_acc=args.split_accuracy,
                split_edge_acc=args.split_edge_accuracy,
                prev_tiles=prev_tiles,'''
    text = replace_once(text, old_contour, new_contour, "adaptive split scoring")

    old_mux = '''                fps=fps,
                audio_offset_s=args.frame / fps,
            )'''
    new_mux = '''                fps=sample_fps,
                audio_offset_s=args.frame / source_fps,
                video_codec=args.video_codec,
                video_crf=args.video_crf,
                video_preset=args.video_preset,
                audio_bitrate=args.audio_bitrate,
                output_fps=(args.export_fps or source_fps),
                audio_offset_ms=args.audio_offset_ms,
            )  # studio_v3_export'''
    text = replace_once(text, old_mux, new_mux, "render export configuration")

    old_tempdir = '''        with tempfile.TemporaryDirectory(dir=args.out_dir) as work:
            result = _render_grid(args, T, cap, work)
            os.replace(os.path.join(work, "journey.json"), os.path.join(args.out_dir, "journey.json"))
            return result'''
    new_tempdir = '''        # Keep frame files in the job folder. If encoding fails, completed frames
        # remain available for recovery or a separate encode attempt.
        frames_dir = os.path.join(args.out_dir, "frames")
        if os.path.isdir(frames_dir):
            shutil.rmtree(frames_dir)
        os.makedirs(frames_dir, exist_ok=True)
        try:
            result = _render_grid(args, T, cap, frames_dir)
        except Exception:
            print(f"\nRender stopped. Completed frames, if any, were retained in: {frames_dir}")
            raise
        journey_temp = os.path.join(frames_dir, "journey.json")
        if os.path.isfile(journey_temp):
            os.replace(journey_temp, os.path.join(args.out_dir, "journey.json"))
        return result'''
    text = replace_once(text, old_tempdir, new_tempdir, "persistent frame recovery")
    if "import shutil" not in text:
        text = replace_once(text, "import tempfile", "import tempfile\nimport shutil", "persistent frame support import")

    backup = path.with_suffix(".py.pre-v3")
    if not backup.exists():
        shutil.copy2(path, backup)
    path.write_text(text, encoding="utf-8", newline="\n")


def apply(engine: Path) -> None:
    """Patch a staged copy first; commit only after every file parses cleanly."""
    required = ["main.py", "tile_bank.py", "journey.py", "audio_video.py"]
    missing = [name for name in required if not (engine / name).is_file()]
    if missing:
        raise RuntimeError("Upstream engine is incomplete; missing: " + ", ".join(missing))

    with tempfile.TemporaryDirectory(prefix=".studio_v3_patch_", dir=engine) as temp_dir:
        stage = Path(temp_dir)
        for name in required:
            live = engine / name
            pristine_backup = live.with_suffix(".py.pre-v3")
            # Always rebuild from the preserved upstream original when available.
            source = pristine_backup if pristine_backup.is_file() else live
            shutil.copy2(source, stage / name)

        patch_journey(stage)
        patch_audio_video(stage)
        patch_tile_bank(stage)
        patch_main(stage)

        for name in required:
            ast.parse((stage / name).read_text(encoding="utf-8"), filename=name)

        # Keep the original source files and replace patched files atomically.
        for name in required:
            live = engine / name
            staged_backup = (stage / name).with_suffix(".py.pre-v3")
            live_backup = live.with_suffix(".py.pre-v3")
            if staged_backup.is_file() and not live_backup.exists():
                backup_temp = live_backup.with_name(live_backup.name + ".tmp")
                shutil.copy2(staged_backup, backup_temp)
                os.replace(backup_temp, live_backup)
            patched_temp = live.with_name(live.name + ".v3.tmp")
            shutil.copy2(stage / name, patched_temp)
            os.replace(patched_temp, live)

    marker_temp = engine / (MARKER + ".tmp")
    marker_temp.write_text(
        f"Geo-Silhouette Studio V3 patch applied {datetime.now().isoformat()}\n",
        encoding="utf-8",
    )
    os.replace(marker_temp, engine / MARKER)
    print("V3 engine patches applied and Python syntax checks passed.")

if __name__ == "__main__":
    if len(sys.argv) > 1:
        engine_path = Path(sys.argv[1]).resolve()
    else:
        engine_path = Path(__file__).resolve().parent / "geo-silhouette"
    try:
        apply(engine_path)
    except Exception as exc:
        print(f"V3 PATCH FAILED: {exc}", file=sys.stderr)
        raise SystemExit(1)
