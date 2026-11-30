"""用 ffmpeg 生成小体积测试样本（每个约 8KB，1 秒 320x180）。"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

VIDEOS = 20


def make_one(path: Path, creation_time: str | None = None, mtime: float | None = None) -> None:
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-f", "lavfi", "-i", "testsrc=duration=1:size=320x180:rate=10",
        "-map_metadata", "-1",
    ]
    if creation_time:
        cmd += ["-metadata", f"creation_time={creation_time}"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(path)]
    subprocess.run(cmd, check=True, capture_output=True)
    if mtime is not None:
        os.utime(path, (mtime, mtime))


def build(out_dir: Path, count: int = VIDEOS) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    files: list[Path] = []
    base_mtime = 1760000000  # 2025-10-09 附近，明显不同于元数据时间
    for i in range(1, count + 1):
        day = 15 + (i - 1) % 5
        hour = 8 + (i - 1) % 10
        minute = (i * 7) % 60
        stamp = f"2026-10-{day:02d}T{hour:02d}:{minute:02d}:00Z"

        if i <= 10:
            # 前 10 个：带容器 creation_time，文件名不带日期
            name = f"clip_{i:03d}.mp4"
            make_one(out_dir / name, creation_time=stamp)
        elif i <= 15:
            # 中 5 个：只有文件名带日期，无元数据
            d = 15 + (i - 11) % 5
            name = f"VID_202610{d:02d}_{hour:02d}{minute:02d}00.mp4"
            make_one(out_dir / name)
        else:
            # 后 5 个：无日期文件名、无元数据 → fs mtime 兜底
            name = f"take_{i:03d}.mp4"
            make_one(out_dir / name, mtime=base_mtime + i * 60)
        files.append(out_dir / name)
    return files


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("sample-videos")
    paths = build(target)
    print(f"生成 {len(paths)} 个样本到 {target.resolve()}")
