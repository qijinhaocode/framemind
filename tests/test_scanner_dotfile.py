"""回归测试：macOS ._ AppleDouble 伴生文件不得入库为视频。

运行：.venv/bin/python tests/test_scanner_dotfile.py
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main() -> int:
    fixture = Path(tempfile.mkdtemp(prefix="fm-dotfile-"))
    dbhome = Path(tempfile.mkdtemp(prefix="fm-dotfile-db-"))
    os.environ["FRAMEMIND_HOME"] = str(dbhome)

    # 造一个真视频（用 ffmpeg 生成 1 秒测试视频）和一个 ._ 伴生文件
    ffmpeg = "ffmpeg"
    real = fixture / "real.mp4"
    p = subprocess.run([ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i",
                        "color=c=blue:s=64x64:d=1", str(real)], capture_output=True)
    if p.returncode != 0 or not real.exists():
        print("FAIL | 无法生成测试视频"); return 1
    # 图片：用 ffmpeg 生成一张 jpg（无需 camera 文件）
    jpg = fixture / "photo.jpg"
    subprocess.run([ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i",
                    "color=c=red:s=64x64:d=1", "-frames:v", "1", str(jpg)], capture_output=True)
    (fixture / "._real.mp4").write_bytes(b"\x00" * 4096)
    (fixture / "._photo.jpg").write_bytes(b"\x00" * 4096)

    from framemind import scanner  # noqa: E402
    from framemind.db import connect, init_db  # noqa: E402
    init_db()

    r = scanner.scan(str(fixture), write_json=False)
    with connect() as c:
        rows = c.execute("SELECT original_name, media_kind FROM videos ORDER BY original_name").fetchall()
        names = [(row["original_name"], row["media_kind"]) for row in rows]

    ok = (r.get("files_found") == 2
          and ("photo.jpg", "image") in names
          and ("real.mp4", "video") in names)
    print(f"{'PASS' if ok else 'FAIL'} | ._ 过滤 + 图片入库 | found={r.get('files_found')} rows={names}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
