from __future__ import annotations

"""Apply the V4 compatibility, recovery, export and multi-country patches.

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
import time
from datetime import datetime
from pathlib import Path

MARKER = ".studio_v4_patched"

JOURNEY_SOURCE = r'''from __future__ import annotations

import json
import math
import os
import shutil
import threading
import time
import uuid
from pathlib import Path

START_POINT = (21.0285, 105.8542)
_JOURNEY_LOCK = threading.RLock()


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
            provinces = [str(item)[:80] for item in provinces if isinstance(item, (str, int))]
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


def _replace_with_retry(source, destination, attempts=7):
    last_error = None
    for attempt in range(attempts):
        try:
            os.replace(source, destination)
            return
        except OSError as exc:
            last_error = exc
            winerror = getattr(exc, "winerror", None)
            transient = isinstance(exc, PermissionError) or winerror in {5, 32, 33}
            if not transient or attempt + 1 >= attempts:
                raise
            time.sleep(min(1.0, 0.06 * (2 ** attempt)))
    if last_error:
        raise last_error


def _backup_corrupt_file(path):
    stamp = time.strftime("%Y%m%d_%H%M%S")
    backup = path.with_name(path.name + f".corrupt_{stamp}_{uuid.uuid4().hex[:6]}")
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
                    data = _validated_data(json.load(handle))
                try:
                    _atomic_save(path, data)
                    print("[journey] Recovered the last valid backup and repaired journey.json.")
                except OSError as repair_error:
                    print(f"[journey] WARNING: recovered history in memory but could not repair the file: {repair_error}")
                return data
            except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
                pass
        print("[journey] No valid backup found. Starting a fresh journey history; rendering will continue.")
        return _default_data()


def _atomic_save(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = _validated_data(data)
    backup = path.with_name(path.name + ".bak")
    if path.is_file():
        try:
            with path.open("r", encoding="utf-8") as handle:
                current = _validated_data(json.load(handle))
            if current.get("frames"):
                backup_temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.bak.tmp")
                try:
                    shutil.copy2(path, backup_temp)
                    _replace_with_retry(backup_temp, backup)
                finally:
                    backup_temp.unlink(missing_ok=True)
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
            pass

    temp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex}.tmp")
    try:
        with temp.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(data, handle, ensure_ascii=False, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        _replace_with_retry(temp, path)
    finally:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass


def update_journey(path, frame_idx, lat, lon, provinces, photos=4, iou=None):
    frame_idx = int(frame_idx)
    lat, lon = float(lat), float(lon)
    photos = max(0, int(photos))
    if frame_idx < 0 or not (math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("Invalid journey frame index or coordinates")
    iou = None if iou is None else float(iou)
    if iou is not None and not math.isfinite(iou):
        iou = None
    provinces = [str(item)[:80] for item in provinces if isinstance(item, (str, int))]
    path = Path(path)
    with _JOURNEY_LOCK:
        data = load_journey(path)
        data.setdefault("frames", {})[str(frame_idx)] = {
            "lat": lat, "lon": lon, "provinces": provinces,
            "photos": photos, "iou": iou,
        }
        data = _validated_data(data)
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
    backup = path.with_suffix(".py.pre-v4")
    if not backup.exists():
        shutil.copy2(path, backup)
    path.write_text(JOURNEY_SOURCE, encoding="utf-8", newline="\n")


def patch_audio_video(engine: Path) -> None:
    path = engine / "audio_video.py"
    text = path.read_text(encoding="utf-8")
    if "studio_v4_encoding" in text:
        return

    text = replace_once(
        text,
        "def extract_audio_from_video(video_path, out_audio_path):",
        'def extract_audio_from_video(video_path, out_audio_path, audio_bitrate="192k"):',
        "audio extraction signature",
    )
    text = replace_once(
        text,
        'base + ["-c:a", "aac", "-b:a", "192k", out_audio_path]',
        'base + ["-c:a", "aac", "-b:a", str(audio_bitrate), out_audio_path]',
        "audio fallback bitrate",
    )

    mux_pattern = r"(?ms)^def mux_frames_with_audio\(.*?(?=^if __name__ == [\"']__main__[\"']|\Z)"
    if len(list(re.finditer(mux_pattern, text))) != 1:
        raise RuntimeError("Could not safely patch audio/video export: mux_frames_with_audio was not found exactly once.")
    mux_source = r'''# studio_v4_encoding
def mux_frames_with_audio(
    frame_pattern, audio_path, out_video_path, fps=30, start_number=0, audio_offset_s=0.0,
    *, frame_count=None, overwrite=True, video_codec="h264", video_crf=18,
    video_preset="medium", audio_bitrate="192k", output_fps=None, audio_offset_ms=0.0,
):
    if not (0 < float(fps) <= 240):
        raise ValueError("Frame rate must be greater than 0 and no more than 240 FPS.")
    if frame_count is not None and int(frame_count) < 1:
        raise ValueError("Frame count must be a positive integer.")
    if int(video_crf) < 0 or int(video_crf) > 51:
        raise ValueError("Video CRF must be between 0 and 51.")

    os.makedirs(os.path.dirname(os.path.abspath(out_video_path)), exist_ok=True)
    cmd = [
        _ffmpeg(), "-y" if overwrite else "-n", "-hide_banner", "-loglevel", "error",
        "-framerate", str(float(fps)), "-start_number", str(int(start_number)),
        "-i", frame_pattern,
    ]
    if audio_path and os.path.isfile(audio_path):
        if audio_offset_ms:
            cmd += ["-itsoffset", f"{float(audio_offset_ms) / 1000.0:.6f}"]
        if audio_offset_s:
            cmd += ["-ss", f"{float(audio_offset_s):.6f}"]
        cmd += [
            "-i", audio_path, "-map", "0:v:0", "-map", "1:a:0",
            "-c:a", "aac", "-b:a", str(audio_bitrate), "-af", "apad", "-shortest",
        ]
    else:
        cmd += ["-map", "0:v:0"]

    if frame_count is not None:
        cmd += ["-frames:v", str(int(frame_count))]
    if output_fps is not None and float(output_fps) > 0:
        cmd += ["-vf", f"fps={float(output_fps):g}"]

    codec = "libx265" if str(video_codec).lower() in ("h265", "hevc", "libx265") else "libx264"
    cmd += [
        "-c:v", codec, "-preset", str(video_preset), "-pix_fmt", "yuv420p",
        "-crf", str(int(video_crf)),
    ]
    if codec == "libx265":
        cmd += ["-tag:v", "hvc1"]
    cmd += ["-movflags", "+faststart", out_video_path]

    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg mux failed:\n{(result.stderr or '')[-1200:]}")
    return out_video_path


'''
    text = re.sub(mux_pattern, lambda _: mux_source, text, count=1)
    backup = path.with_suffix('.py.pre-v4')
    if not backup.exists():
        shutil.copy2(path, backup)
    path.write_text(text, encoding='utf-8', newline='\n')



def patch_frame_cache(engine: Path) -> None:
    path = engine / "frame_cache.py"
    text = path.read_text(encoding="utf-8")
    if "studio_v4_frame_cache" in text:
        return
    pattern = r"(?ms)^def encode_cache\(.*?(?=^if __name__ == [\"']__main__[\"']|\Z)"
    if len(list(re.finditer(pattern, text))) != 1:
        raise RuntimeError("Could not safely patch frame-cache encoder: encode_cache was not found exactly once.")
    replacement = r'''def encode_cache(
    folder, output, *, fps=None, video_codec="h264", video_crf=18,
    video_preset="medium", audio_bitrate="192k", output_fps=None,
    audio_offset_ms=0.0,
):
    folder = Path(folder).resolve()
    output = Path(output).resolve()
    if output.suffix.lower() != ".mp4" or output.exists():
        raise ValueError("Choose a new .mp4 output file")
    if (folder / MANIFEST).exists():
        data = read_manifest(folder)
        if fps is not None:
            raise ValueError("Saved frame cache already contains the original FPS")
        first, count, rate, offset = 0, data["count"], data["fps"], data["audio_offset"]
        audio = folder / AUDIO if data["has_audio"] else None
        if audio and (audio.is_symlink() or not audio.is_file() or not audio.stat().st_size):
            raise ValueError("Saved audio is missing")
    else:
        if fps is None or not 0 < fps <= 240:
            raise ValueError("Set --fps to the original frame rate for a legacy PNG folder")
        names = sorted(
            int(p.stem[6:]) for p in folder.glob("frame_*.png")
            if p.stem[6:].isdigit() and p.name == PATTERN % int(p.stem[6:])
        )
        if not names or names[-1] - names[0] + 1 != len(names):
            raise ValueError("Expected a contiguous sequence of frame_00000.png files")
        first, count, rate, offset, audio = names[0], len(names), fps, 0, None

    validate_frames(folder, first, count)
    # studio_v4_frame_cache: recovery export uses the same output settings.
    return mux_frames_with_audio(
        str(folder / PATTERN), str(audio) if audio else None, str(output),
        fps=rate, start_number=first, audio_offset_s=offset,
        audio_offset_ms=audio_offset_ms, frame_count=count, overwrite=False,
        video_codec=video_codec, video_crf=video_crf, video_preset=video_preset,
        audio_bitrate=audio_bitrate, output_fps=output_fps,
    )


'''
    text = re.sub(pattern, lambda _: replacement, text, count=1)
    backup = path.with_suffix('.py.pre-v4')
    if not backup.exists():
        shutil.copy2(path, backup)
    path.write_text(text, encoding='utf-8', newline='\n')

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
    backup = path.with_suffix(".py.pre-v4")
    if not backup.exists():
        shutil.copy2(path, backup)
    path.write_text(text, encoding="utf-8", newline="\n")



def patch_tile_cache(engine: Path) -> None:
    # Make Esri tile caching safe under concurrent Windows file access.
    path = engine / "tile_bank.py"
    text = path.read_text(encoding="utf-8")
    if "studio_v4_tile_cache" in text:
        return

    if "import threading" not in text:
        if "import tempfile\n" not in text:
            raise RuntimeError("Could not safely patch tile cache: tempfile import anchor is missing.")
        text = text.replace("import tempfile\n", "import tempfile\nimport threading\nimport time\n", 1)
    else:
        if not re.search(r"(?m)^import time$", text):
            text = re.sub(r"(?m)^import threading$", "import threading\nimport time", text, count=1)

    replacement = r'''# studio_v4_tile_cache: striped locks avoid duplicate same-tile writes without
# retaining one lock object per tile for the lifetime of the render process.
_TILE_CACHE_LOCKS = tuple(threading.Lock() for _ in range(257))


def _tile_cache_lock(path):
    key = os.path.normcase(os.path.abspath(path))
    return _TILE_CACHE_LOCKS[hash(key) % len(_TILE_CACHE_LOCKS)]


def fetch_esri_tile(z, x, y):
    # Fetch a tile; cache writes are best-effort and never fail the render.
    try:
        os.makedirs(TILE_CACHE_DIR, exist_ok=True)
    except OSError as exc:
        print(f"[cache] WARNING: cache directory is unavailable; using downloaded tiles in memory: {exc}", flush=True)

    path = os.path.join(TILE_CACHE_DIR, f"{z}_{x}_{y}.jpg")
    with _tile_cache_lock(path):
        try:
            with Image.open(path) as im:
                im.load()
                return np.array(im.convert("RGB"))
        except (OSError, ValueError):
            pass  # Missing, locked, or incomplete cache entry; fetch a clean copy.

        url = ESRI_URL.format(z=z, x=x, y=y)
        response = None
        last_error = None
        for attempt in range(4):
            try:
                response = _SESSION.get(url, timeout=(10, 30))
                response.raise_for_status()
                with Image.open(BytesIO(response.content)) as im:
                    im.load()
                    rgb = np.array(im.convert("RGB"))
                break
            except (requests.RequestException, OSError, ValueError) as exc:
                last_error = exc
                if attempt == 3:
                    raise RuntimeError(f"Could not fetch Esri tile {z}/{x}/{y} after four attempts: {exc}") from exc
                time.sleep(0.35 * (2 ** attempt))

        if response is None:
            raise RuntimeError(f"Could not fetch Esri tile {z}/{x}/{y}: no response was received.")

        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(
                dir=TILE_CACHE_DIR, prefix=f".{z}_{x}_{y}_", suffix=".tmp", delete=False
            ) as tmp:
                temp_path = tmp.name
                tmp.write(response.content)
                tmp.flush()
                os.fsync(tmp.fileno())

            for attempt in range(6):
                try:
                    os.replace(temp_path, path)
                    temp_path = None
                    break
                except OSError as exc:
                    winerror = getattr(exc, "winerror", None)
                    transient = isinstance(exc, PermissionError) or winerror in {5, 32, 33}
                    if transient and attempt < 5:
                        time.sleep(0.06 * (2 ** attempt))
                        continue
                    print(
                        f"[cache] WARNING: could not store tile {z}/{x}/{y}; continuing with the in-memory tile: {exc}",
                        flush=True,
                    )
                    break
        except OSError as exc:
            print(
                f"[cache] WARNING: tile {z}/{x}/{y} was downloaded but not cached; continuing in memory: {exc}",
                flush=True,
            )
        finally:
            if temp_path:
                try:
                    os.remove(temp_path)
                except OSError:
                    pass

        return rgb


'''
    pattern = r"(?ms)^def fetch_esri_tile\(z, x, y\):\n.*?(?=^def _harmonize_tile_contrast\()"
    matches = list(re.finditer(pattern, text))
    if len(matches) != 1:
        raise RuntimeError(f"Could not safely patch Esri tile cache: expected one fetch_esri_tile function, found {len(matches)}.")
    text = re.sub(pattern, replacement, text, count=1)
    backup = path.with_suffix(".py.pre-v4")
    if not backup.exists():
        shutil.copy2(path, backup)
    path.write_text(text, encoding="utf-8", newline="\n")


def patch_main(engine: Path) -> None:
    path = engine / "main.py"
    text = path.read_text(encoding="utf-8")
    if "--countries" in text and "studio_v4_export" in text and "--sample-fps" in text:
        return

    text = replace_once(
        text,
        'from tile_bank import VietnamTileBank, compose_tile_grid_rgb',
        'from tile_bank import VietnamTileBank, MultiCountryTileBank, compose_tile_grid_rgb',
        "tile-bank import",
    )
    text = replace_once(
        text,
        '        bank = VietnamTileBank(country=country)',
        '''        selected_countries = getattr(args, "countries", None) or [country]
        bank = (MultiCountryTileBank(countries=selected_countries) if len(selected_countries) > 1
                else VietnamTileBank(country=selected_countries[0]))''',
        "tile-bank construction",
    )
    text = replace_once(
        text,
        'p.add_argument("--grid-size", type=int, choices=[2, 4, 8], default=None, help="Force uniform 2x2/4x4/8x8 (default: adaptive Quadtree)")',
        'p.add_argument("--grid-size", type=int, choices=[4, 8, 16], default=None, help="Force uniform 4x4/8x8/16x16 grid")',
        "normal grid density options",
    )
    text = replace_once(
        text,
        'p.add_argument("--max-depth", type=int, choices=[1, 2, 3], default=3, help="Quadtree max depth (1=2x2, 2=4x4, 3=8x8)")',
        'p.add_argument("--max-depth", type=int, choices=[2, 3, 4], default=4, help="Adaptive maximum grid density (2=4x4, 3=8x8, 4=16x16)")',
        "adaptive depth options",
    )
    country_anchor = '    p.add_argument("--country", default="VNM", help="ISO-3 country code (e.g. VNM, JPN, KOR, THA, IDN, ITA, GBR, FRA, USA)")'
    country_additions = country_anchor + '''
    p.add_argument("--countries", default=None, type=lambda value: [x.strip().upper() for x in value.split(",") if x.strip()], help="Comma-separated ISO-3 tile source countries (up to four in Studio V4)")
    p.add_argument("--video-codec", choices=["h264", "h265"], default="h264")
    p.add_argument("--video-crf", type=int, default=18)
    p.add_argument("--video-preset", choices=["ultrafast", "fast", "medium", "slow", "veryslow"], default="medium")
    p.add_argument("--audio-bitrate", default="192k")
    p.add_argument("--audio-offset-ms", type=float, default=0.0, help="Shift extracted soundtrack in milliseconds; positive delays, negative advances")
    p.add_argument("--sample-fps", type=float, default=0.0, help="Source sampling rate; zero samples every source frame")
    p.add_argument("--export-fps", type=float, default=0.0, help="Output playback FPS; zero preserves sampled frame timing")
    p.add_argument("--split-accuracy", type=float, default=0.965, help="Adaptive split threshold for whole-cell matching accuracy")
    p.add_argument("--split-edge-accuracy", type=float, default=0.90, help="Adaptive split threshold for silhouette-edge matching accuracy")
    p.add_argument("--uniform-contour", action="store_true", help="Subdivide every non-flat silhouette cell to the selected maximum density")'''
    text = replace_once(text, country_anchor, country_additions, "country and V4 render options")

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
    fps = sample_fps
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
        if frame_step > 1.00001:
            cap.set(cv2.CAP_PROP_POS_FRAMES, fidx)
        else:
            fidx = args.frame + i
        ok, frame = cap.read()
        if not ok:
            raise RuntimeError(f"Failed to read frame {fidx}")'''
    text = replace_once(text, old_loop, new_loop, "source frame sampling and pause loop")

    old_contour = '''                uniform_contour=True,
                prev_tiles=prev_tiles,'''
    new_contour = '''                uniform_contour=args.uniform_contour,
                split_acc=args.split_accuracy,
                split_edge_acc=args.split_edge_accuracy,
                prev_tiles=prev_tiles,'''
    text = replace_once(text, old_contour, new_contour, "adaptive split scoring")

    # Preserve source audio offset using the source FPS, not the lower render/sample FPS.
    old_cache_save = 'save_manifest(work, args.num_frames, fps, args.frame / fps, bool(audio))'
    new_cache_save = 'save_manifest(work, args.num_frames, fps, args.frame / source_fps, bool(audio))'
    text = replace_once(text, old_cache_save, new_cache_save, "frame-cache audio offset")

    # A failed frame render or manifest validation must leave the partial frames in the job folder.
    render_line = '            result, fps, audio = _render_grid(args, T, cap, work)'
    render_line_new = '''            try:
                result, fps, audio = _render_grid(args, T, cap, work)
            except Exception:
                if cache and not os.path.lexists(cache):
                    try:
                        os.replace(work, cache)
                        print(f"\\nPartial frame cache preserved for recovery: {cache}")
                    except OSError as preserve_error:
                        print(f"\\nWARNING: could not preserve partial frame cache: {preserve_error}")
                raise'''
    text = replace_once(text, render_line, render_line_new, "partial-frame preservation")
    save_line = '                save_manifest(work, args.num_frames, fps, args.frame / source_fps, bool(audio))'
    save_line_new = '''                try:
                    save_manifest(work, args.num_frames, fps, args.frame / source_fps, bool(audio))
                except Exception:
                    if not os.path.lexists(cache):
                        try:
                            os.replace(work, cache)
                            print(f"\\nFrame cache preserved despite manifest error: {cache}")
                        except OSError as preserve_error:
                            print(f"\\nWARNING: could not preserve temporary frames: {preserve_error}")
                    raise'''
    text = replace_once(text, save_line, save_line_new, "manifest-error frame preservation")

    text = replace_once(
        text,
        '                        encode_cache(cache, out_mp4)',
        '''                        encode_cache(
                            cache, out_mp4, video_codec=args.video_codec, video_crf=args.video_crf,
                            video_preset=args.video_preset, audio_bitrate=args.audio_bitrate,
                            output_fps=(args.export_fps or fps), audio_offset_ms=args.audio_offset_ms,
                        )''',
        "retained-frame export settings",
    )
    old_mux = '''                        mux_frames_with_audio(
                            os.path.join(work, "frame_%05d.png"), audio, out_mp4,
                            fps=fps, audio_offset_s=args.frame / fps,
                        )'''
    new_mux = '''                        mux_frames_with_audio(
                            os.path.join(work, "frame_%05d.png"), audio, out_mp4,
                            fps=fps, audio_offset_s=args.frame / source_fps,
                            video_codec=args.video_codec, video_crf=args.video_crf,
                            video_preset=args.video_preset, audio_bitrate=args.audio_bitrate,
                            output_fps=(args.export_fps or fps), audio_offset_ms=args.audio_offset_ms,
                        )'''
    text = replace_once(text, old_mux, new_mux, "direct video export settings")
    text = text.replace('            )  # studio_v3_export', '            )  # studio_v4_export')

    text += "\n# studio_v4_export\n"
    backup = path.with_suffix('.py.pre-v4')
    if not backup.exists():
        shutil.copy2(path, backup)
    path.write_text(text, encoding='utf-8', newline='\n')


def _replace_with_retry(source: Path, destination: Path, attempts: int = 7) -> None:
    last_error = None
    for attempt in range(attempts):
        try:
            os.replace(source, destination)
            return
        except OSError as exc:
            last_error = exc
            winerror = getattr(exc, "winerror", None)
            transient = isinstance(exc, PermissionError) or winerror in {5, 32, 33}
            if not transient or attempt + 1 >= attempts:
                raise
            time.sleep(min(1.0, 0.06 * (2 ** attempt)))
    if last_error:
        raise last_error


def apply(engine: Path) -> None:
    """Patch a staged copy, validate it, then commit with rollback on failure."""
    required = ["main.py", "tile_bank.py", "journey.py", "audio_video.py", "frame_cache.py"]
    missing = [name for name in required if not (engine / name).is_file()]
    if missing:
        raise RuntimeError("Upstream engine is incomplete; missing: " + ", ".join(missing))

    with tempfile.TemporaryDirectory(prefix=".studio_v4_patch_", dir=engine) as temp_dir:
        stage = Path(temp_dir)
        base_dir = stage / "originals"
        base_dir.mkdir()
        for name in required:
            live = engine / name
            pristine = live.with_suffix(".py.pre-v4")
            source = pristine if pristine.is_file() else live
            shutil.copy2(source, base_dir / name)
            shutil.copy2(source, stage / name)

        patch_journey(stage)
        patch_audio_video(stage)
        patch_frame_cache(stage)
        patch_tile_bank(stage)
        patch_tile_cache(stage)
        patch_main(stage)

        for name in required:
            ast.parse((stage / name).read_text(encoding="utf-8"), filename=name)

        # Preserve pristine sources first. All replacements are prepared before
        # the first live file is touched.
        pending = []
        for name in required:
            live = engine / name
            backup = live.with_suffix(".py.pre-v4")
            if not backup.exists():
                backup_temp = engine / f".{backup.name}.{os.getpid()}.tmp"
                shutil.copy2(base_dir / name, backup_temp)
                _replace_with_retry(backup_temp, backup)
            patched_temp = engine / f".{name}.{os.getpid()}.{os.urandom(4).hex()}.v4.tmp"
            shutil.copy2(stage / name, patched_temp)
            pending.append((name, live, patched_temp))

        committed = []
        try:
            for name, live, patched_temp in pending:
                _replace_with_retry(patched_temp, live)
                committed.append((name, live))
        except Exception as commit_error:
            rollback_errors = []
            for name, live in reversed(committed):
                restore_temp = engine / f".{name}.{os.getpid()}.{os.urandom(4).hex()}.rollback.tmp"
                try:
                    shutil.copy2(base_dir / name, restore_temp)
                    _replace_with_retry(restore_temp, live)
                except Exception as rollback_error:
                    rollback_errors.append(f"{name}: {rollback_error}")
                    restore_temp.unlink(missing_ok=True)
            for _, _, patched_temp in pending:
                patched_temp.unlink(missing_ok=True)
            if rollback_errors:
                raise RuntimeError(
                    f"Patch commit failed ({commit_error}); rollback also had errors: " + "; ".join(rollback_errors)
                ) from commit_error
            raise RuntimeError(f"Patch commit failed and the original engine files were restored: {commit_error}") from commit_error

    marker_temp = engine / (MARKER + ".tmp")
    marker_temp.write_text(
        f"Geo-Silhouette Studio V4 patch applied {datetime.now().isoformat()}\n",
        encoding="utf-8",
    )
    _replace_with_retry(marker_temp, engine / MARKER)
    print("V4 engine patches applied and all patched Python files passed syntax validation.")

if __name__ == "__main__":
    if len(sys.argv) > 1:
        engine_path = Path(sys.argv[1]).resolve()
    else:
        engine_path = Path(__file__).resolve().parent / "geo-silhouette"
    try:
        apply(engine_path)
    except Exception as exc:
        print(f"V4 PATCH FAILED: {exc}", file=sys.stderr)
        raise SystemExit(1)
