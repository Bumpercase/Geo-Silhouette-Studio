from __future__ import annotations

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
