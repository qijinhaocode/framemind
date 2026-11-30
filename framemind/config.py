from __future__ import annotations

import os
from pathlib import Path

APP_HOME = Path(os.environ.get("FRAMEMIND_HOME", Path.home() / ".framemind"))
DB_PATH = APP_HOME / "index.db"

VIDEO_EXTS = {
    ".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm",
    ".mts", ".m2ts", ".mpg", ".mpeg",
}
IMAGE_EXTS = {
    ".jpg", ".jpeg", ".png", ".heic", ".heif", ".tif", ".tiff",
    ".webp", ".bmp", ".dng", ".cr2", ".cr3", ".nef", ".arw",
}
ALL_MEDIA_EXTS = VIDEO_EXTS | IMAGE_EXTS


def ensure_home() -> None:
    APP_HOME.mkdir(parents=True, exist_ok=True)


def is_video(path: str | Path) -> bool:
    return Path(path).suffix.lower() in VIDEO_EXTS


def is_image(path: str | Path) -> bool:
    return Path(path).suffix.lower() in IMAGE_EXTS


def is_media(path: str | Path) -> bool:
    return Path(path).suffix.lower() in ALL_MEDIA_EXTS


def media_kind(path: str | Path) -> str:
    """'image' 或 'video'。"""
    return "image" if is_image(path) else "video"
