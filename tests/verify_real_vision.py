"""用真实素材验证 V0.3 视觉描述准确度。

用法：.venv/bin/python tests/verify_real_vision.py "路径::ground truth" ...
对每段视频：ffprobe → 抽代表帧 → qwen2.5vl 描述 → 打印 ground truth 供对照。
抽帧走 vision.py 同一套代码，帧缓存到 /tmp/fm-real-frames。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from framemind import vision  # noqa: E402

OUT = Path("/tmp/fm-real-frames")


def probe(path: str) -> dict:
    p = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "format=duration:stream=width,height", "-of", "json", path],
        capture_output=True, text=True, timeout=20,
    )
    d = json.loads(p.stdout or "{}")
    stream = (d.get("streams") or [{}])[0]
    return {
        "duration": round(float((d.get("format") or {}).get("duration", 0)), 1),
        "width": stream.get("width"),
        "height": stream.get("height"),
    }


def main() -> int:
    for i, arg in enumerate(sys.argv[1:]):
        if "::" not in arg:
            print(f"SKIP | 参数缺 :: : {arg}")
            continue
        path, truth = arg.split("::", 1)
        print(f"\n{'=' * 70}\n素材: {Path(path).name}\n文件名 ground truth: {truth}")
        try:
            info = probe(path)
            print(f"时长: {info['duration']}s  分辨率: {info['width']}×{info['height']}")
            at = info["duration"] / 2 if info["duration"] else 0.0
            # video_id 必须每段唯一，否则抽帧缓存文件名相同会串图
            frame = vision.extract_frame(path, at, OUT, f"real{i}", 0)
            if not frame:
                print("FAIL | 抽帧失败")
                continue
            print(f"代表帧: {frame}")
            desc = vision.describe_frame(frame)
            print(f"VL 描述: {json.dumps(desc, ensure_ascii=False)}")
        except Exception as e:  # noqa: BLE001
            print(f"FAIL | {type(e).__name__}: {e}")
    print(f"\n帧目录: {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
