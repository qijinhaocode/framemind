from __future__ import annotations

import hashlib
import json
import os
import platform
import sqlite3
from datetime import datetime
from pathlib import Path

from . import metadata
from .config import is_media, media_kind
from .db import connect


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _volume_id(root: str) -> str:
    """多磁盘统一索引的稳定分区标识。macOS/Linux 用 st_dev，Windows 用盘符。"""
    st = os.stat(root)
    if platform.system() == "Windows":
        return Path(root).drive.upper() or "UNKNOWN"
    return str(st.st_dev)


def quick_fingerprint(path: str) -> str:
    """size + mtime_ns + 前 1MB SHA256。全量 SHA256 留给手动深度校验。"""
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            h.update(f.read(1024 * 1024))
    except OSError:
        pass
    st = os.stat(path)
    return f"{st.st_size}:{st.st_mtime_ns}:{h.hexdigest()}"


def full_sha256(path: str, chunk: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _next_video_id(conn: sqlite3.Connection) -> str:
    row = conn.execute(
        "SELECT video_id FROM videos ORDER BY video_id DESC LIMIT 1"
    ).fetchone()
    if not row:
        return "v_000001"
    try:
        n = int(str(row["video_id"]).lstrip("v_")) + 1
    except ValueError:
        n = 1
    return f"v_{n:06d}"


def write_sidecar(video: sqlite3.Row) -> str:
    """旁路 JSON：与原视频同目录、同名 + .json。不修改原视频。"""
    data = {
        "video_id": video["video_id"],
        "original_filename": video["original_name"],
        "current_filename": video["current_name"],
        "abs_path": video["abs_path"],
        "root_path": video["root_path"],
        "sha256": video["sha256"],
        "recorded_at": video["recorded_at"],
        "time_source": video["time_source"],
        "duration_sec": video["duration_sec"],
        "width": video["width"],
        "height": video["height"],
        "fps": video["fps"],
        "codec": video["codec"],
        "device_model": video["device_model"],
        "orientation": video["orientation"],
        "manual_notes": video["manual_notes"],
        "manual_tags": video["manual_tags"],
        "analysis_version": video["analysis_version"],
        "analyzed_at": _now(),
    }
    sidecar = video["abs_path"] + ".json"
    with open(sidecar, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    return sidecar


def scan(root: str, write_json: bool = True, progress=None) -> dict:
    """扫描用户选择的文件夹。只体检、不移动、不重命名、不改原视频字节。"""
    root = str(Path(root).expanduser().resolve())
    if not os.path.isdir(root):
        raise ValueError(f"不是有效目录: {root}")

    volume = _volume_id(root)
    started = _now()
    summary = {
        "root": root, "volume_uuid": volume,
        "files_found": 0, "files_new": 0, "files_changed": 0, "files_deleted": 0,
        "run_id": None, "status": "done", "error": None,
    }
    touched_ids: list[str] = []

    try:
        with connect() as conn:
            conn.execute(
                "INSERT INTO roots(root_path, volume_uuid, last_scan_at, enabled) "
                "VALUES (?,?,?,1) ON CONFLICT(root_path) DO UPDATE SET "
                "volume_uuid=excluded.volume_uuid, last_scan_at=excluded.last_scan_at, enabled=1",
                (root, volume, started),
            )
            rows = conn.execute(
                "SELECT * FROM videos WHERE root_path = ?", (root,)
            ).fetchall()
            existing = {r["abs_path"]: r for r in rows}
            seen: set[str] = set()

            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if not d.startswith(".")]
                for fn in filenames:
                    # macOS AppleDouble 伴生文件（._xxx.mp4，4KB 元数据，非真实视频）
                    if fn.startswith("._"):
                        continue
                    if not is_media(fn):
                        continue
                    path = os.path.join(dirpath, fn)
                    if not os.path.isfile(path):
                        continue
                    seen.add(path)
                    fp = quick_fingerprint(path)
                    row = existing.get(path)
                    kind = media_kind(fn)
                    if row is None:
                        info = metadata.probe(path)
                        meta = metadata.summarize(info, path)
                        vid = _next_video_id(conn)
                        conn.execute(
                            """INSERT INTO videos(
                                 video_id, root_path, volume_uuid, abs_path, original_name,
                                 current_name, size_bytes, sha256, fingerprint, recorded_at,
                                 time_source, duration_sec, width, height, fps, codec,
                                 bit_rate, device_model, orientation, analysis_version,
                                 created_at, updated_at, media_kind, has_audio)
                               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                            (
                                vid, root, volume, path, fn, fn, meta["size_bytes"], None,
                                fp, meta["recorded_at"], meta["time_source"],
                                meta["duration_sec"], meta["width"], meta["height"],
                                meta["fps"], meta["codec"], meta["bit_rate"],
                                meta["device_model"], meta["orientation"], 1,
                                started, started, kind, int(bool(meta.get("has_audio"))),
                            ),
                        )
                        summary["files_new"] += 1
                        touched_ids.append(vid)
                    elif row["fingerprint"] != fp:
                        info = metadata.probe(path)
                        meta = metadata.summarize(info, path)
                        conn.execute(
                            """UPDATE videos SET fingerprint=?, size_bytes=?, recorded_at=?,
                                 time_source=?, duration_sec=?, width=?, height=?, fps=?,
                                 codec=?, bit_rate=?, device_model=?, orientation=?, updated_at=?,
                                 media_kind=?, has_audio=?
                               WHERE video_id=?""",
                            (
                                fp, meta["size_bytes"], meta["recorded_at"], meta["time_source"],
                                meta["duration_sec"], meta["width"], meta["height"],
                                meta["fps"], meta["codec"], meta["bit_rate"],
                                meta["device_model"], meta["orientation"], started,
                                kind, int(bool(meta.get("has_audio"))), row["video_id"],
                            ),
                        )
                        summary["files_changed"] += 1
                        touched_ids.append(row["video_id"])
                    if progress:
                        progress(len(seen))

            missing = set(existing) - seen
            for gone in missing:
                conn.execute("DELETE FROM videos WHERE video_id = ?", (existing[gone]["video_id"],))
            summary["files_deleted"] = len(missing)
            summary["files_found"] = len(seen)

            cur = conn.execute(
                """INSERT INTO scan_runs(root_path, started_at, finished_at, files_found,
                     files_new, files_changed, files_deleted, status, error)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (
                    root, started, _now(), summary["files_found"], summary["files_new"],
                    summary["files_changed"], summary["files_deleted"], "done", None,
                ),
            )
            summary["run_id"] = cur.lastrowid
            conn.commit()

        if write_json and touched_ids:
            with connect() as conn:
                for vid in touched_ids:
                    row = conn.execute("SELECT * FROM videos WHERE video_id=?", (vid,)).fetchone()
                    if row:
                        write_sidecar(row)
        return summary
    except Exception as e:  # noqa: BLE001 - 扫描失败也要落一条 run 记录
        summary["status"] = "failed"
        summary["error"] = f"{type(e).__name__}: {e}"
        with connect() as conn:
            conn.execute(
                """INSERT INTO scan_runs(root_path, started_at, finished_at, files_found,
                     files_new, files_changed, files_deleted, status, error)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (root, started, _now(), 0, 0, 0, 0, "failed", summary["error"]),
            )
            conn.commit()
        return summary
