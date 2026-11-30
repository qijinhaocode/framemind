from __future__ import annotations

import json
import os
import re
import subprocess
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path


def probe(path: str) -> dict:
    """调用 ffprobe，返回 JSON。失败返回 {}，不抛异常（扫描要能继续）。"""
    try:
        p = subprocess.run(
            [
                "ffprobe", "-v", "quiet", "-print_format", "json",
                "-show_format", "-show_streams", path,
            ],
            capture_output=True, text=True, timeout=60,
        )
        if p.returncode != 0:
            return {}
        return json.loads(p.stdout or "{}")
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
        return {}


def _tag(tags: dict | None, *names: str):
    if not tags:
        return None
    lowered = {str(k).lower(): v for k, v in tags.items()}
    for name in names:
        if name.lower() in lowered and lowered[name.lower()] not in (None, ""):
            return str(lowered[name.lower()])
    return None


def _to_local_iso(raw: str | None) -> str | None:
    if not raw:
        return None
    s = raw.strip()
    # EXIF: 2026:10:15 10:30:22
    m = re.match(r"^(\d{4}):(\d{2}):(\d{2})[ T](\d{2}):(\d{2}):(\d{2})", s)
    if m:
        s = f"{m.group(1)}-{m.group(2)}-{m.group(3)}T{m.group(4)}:{m.group(5)}:{m.group(6)}"
    else:
        s = s.replace(" ", "T")
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)  # 本地墙钟时间
    return dt.isoformat(timespec="seconds")


def _from_filename(path: str) -> str | None:
    name = Path(path).name
    patterns = (
        r"VID_(\d{8})_(\d{6})",
        r"IMG_(\d{8})_(\d{6})",
        r"(\d{8})_(\d{6})",
        r"(\d{8})-(\d{6})",
        r"(\d{8})",
    )
    for pat in patterns:
        m = re.search(pat, name, re.IGNORECASE)
        if not m:
            continue
        d = m.group(1)
        t = m.group(2) if m.lastindex and m.lastindex >= 2 else "000000"
        if len(t) != 6:
            t = "000000"
        try:
            return datetime.strptime(d + t, "%Y%m%d%H%M%S").isoformat(timespec="seconds")
        except ValueError:
            continue
    return None


def parse_recorded_time(info: dict, path: str) -> tuple[str | None, str]:
    """按优先级解析拍摄时间，返回 (ISO 字符串, 来源标识)。命中即停。"""
    fmt = info.get("format", {}) or {}
    streams = info.get("streams", []) or []
    video_streams = [s for s in streams if s.get("codec_type") == "video"]
    first_tags = video_streams[0].get("tags", {}) if video_streams else {}

    candidates = (
        ("creation_time", _tag(fmt.get("tags"), "creation_time")),
        ("stream_creation_time", _tag(first_tags, "creation_time")),
        ("quicktime", _tag(fmt.get("tags"), "com.apple.quicktime.creationdate")
         or _tag(first_tags, "com.apple.quicktime.creationdate")),
        ("exif", _tag(fmt.get("tags"), "DateTimeOriginal", "exif:DateTimeOriginal")
         or _tag(first_tags, "DateTimeOriginal", "exif:DateTimeOriginal")),
    )
    for source, raw in candidates:
        iso = _to_local_iso(raw)
        if iso:
            return iso, source

    from_name = _from_filename(path)
    if from_name:
        return from_name, "filename"

    try:
        iso = datetime.fromtimestamp(os.stat(path).st_mtime).isoformat(timespec="seconds")
    except OSError:
        iso = None
    return iso, "fs"


def summarize(info: dict, path: str) -> dict:
    """从 ffprobe 结果提取 V0.1 需要的字段。"""
    fmt = info.get("format", {}) or {}
    streams = info.get("streams", []) or []
    video_streams = [s for s in streams if s.get("codec_type") == "video"]
    audio_streams = [s for s in streams if s.get("codec_type") == "audio"]
    vs = video_streams[0] if video_streams else {}
    tags = fmt.get("tags", {}) or {}
    vs_tags = vs.get("tags", {}) or {}

    width = vs.get("width") or vs.get("coded_width")
    height = vs.get("height") or vs.get("coded_height")
    fps = None
    raw_fps = vs.get("r_frame_rate") or vs.get("avg_frame_rate")
    if raw_fps and "/" in str(raw_fps):
        try:
            fps = round(float(Fraction(str(raw_fps))), 4)
        except (ValueError, ZeroDivisionError):
            fps = None
    elif raw_fps:
        try:
            fps = round(float(raw_fps), 4)
        except ValueError:
            fps = None

    duration = fmt.get("duration") or vs.get("duration")
    try:
        duration = float(duration) if duration not in (None, "") else None
    except (TypeError, ValueError):
        duration = None

    bit_rate = fmt.get("bit_rate") or vs.get("bit_rate")
    try:
        bit_rate = int(bit_rate) if bit_rate not in (None, "") else None
    except (TypeError, ValueError):
        bit_rate = None

    device = _tag(tags, "com.apple.quicktime.model", "model", "encoder")
    recorded, source = parse_recorded_time(info, path)

    if width and height:
        orientation = "竖屏" if height > width else "横屏"
    else:
        orientation = None

    return {
        "size_bytes": os.path.getsize(path) if os.path.exists(path) else 0,
        "duration_sec": duration,
        "width": width,
        "height": height,
        "fps": fps,
        "codec": vs.get("codec_name"),
        "bit_rate": bit_rate,
        "device_model": device,
        "orientation": orientation,
        "recorded_at": recorded,
        "time_source": source,
        "has_audio": bool(audio_streams),
    }
