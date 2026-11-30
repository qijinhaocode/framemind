"""一次性回填：用 ffprobe 重测视频真实音轨，修正重建库丢失的 has_audio。

只读 ffprobe 元数据，不改原始文件。用法：
  .venv/bin/python tests/backfill_has_audio.py [--root "/Volumes/Lenovo PS9/琼库什台"]
"""
from __future__ import annotations

import argparse
import sqlite3
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from framemind.config import DB_PATH  # noqa: E402


def has_audio(path: str) -> bool:
    try:
        p = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "a",
             "-show_entries", "stream=codec_name", "-of", "csv=p=0", path],
            capture_output=True, text=True, timeout=20,
        )
        return bool(p.stdout.strip())
    except (OSError, subprocess.TimeoutExpired):
        return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="")
    args = ap.parse_args()
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    if args.root:
        rows = conn.execute(
            "SELECT video_id, abs_path, has_audio FROM videos "
            "WHERE media_kind='video' AND root_path=?", (args.root,)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT video_id, abs_path, has_audio FROM videos WHERE media_kind='video'"
        ).fetchall()
    changed = 0
    with_audio = 0
    for i, r in enumerate(rows, 1):
        real = has_audio(r["abs_path"])
        if real:
            with_audio += 1
        if int(bool(real)) != (r["has_audio"] or 0):
            conn.execute("UPDATE videos SET has_audio=? WHERE video_id=?",
                         (int(real), r["video_id"]))
            changed += 1
        if i % 50 == 0:
            print(f"  已检查 {i}/{len(rows)}", flush=True)
    conn.commit()
    print(f"检查 {len(rows)} 个视频：有音轨 {with_audio}，修正 {changed} 条 has_audio")
    return 0


if __name__ == "__main__":
    sys.exit(main())
