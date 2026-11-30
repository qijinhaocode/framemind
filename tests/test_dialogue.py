"""对白可信度过滤确定性测试。

运行：.venv/bin/python tests/test_dialogue.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from framemind.dialogue import filter_segments, is_low_confidence  # noqa: E402

RESULTS = []


def record(name, ok, detail=""):
    RESULTS.append((name, ok))
    print(f"{'PASS' if ok else 'FAIL'} | {name}" + (f" | {detail}" if detail else ""), flush=True)


def main():
    # 琼库什台实测幻觉样本（水印字幕单条看不出来，靠下面的跨视频重复测）
    for text, label in [
        ("阿阿阿阿阿阿阿阿阿阿阿", "单字重复"),
        ("我会把你带来的" * 8, "短语重复"),
        ("", "空文本"),
        ("嗯", "极短碎片"),
    ]:
        low, reason = is_low_confidence(text)
        record(f"挡住幻觉：{label}", low, reason)

    # 正常对白应放行
    for text in [
        "欣姐说自己小时候喜欢穿大红色衣服",
        "我们昨天去了赛里木湖，风景特别美",
        "今天风很大，车开得慢一点",
    ]:
        low, reason = is_low_confidence(text)
        record(f"放行正常对白：{text[:10]}", not low, reason)

    # 跨视频重复（水印特征）：同一文本出现在 2 个不同视频
    segs = [
        {"video_id": "v1", "text": "字幕by索兰娅"},
        {"video_id": "v2", "text": "字幕by索兰娅"},
        {"video_id": "v3", "text": "我们出发了去草原"},
    ]
    good, bad = filter_segments(segs)
    record("跨视频重复被标记低可信", len(bad) == 2 and len(good) == 1
           and all(s["low_confidence"] for s in bad),
           f"good={len(good)} bad={len(bad)}")
    record("低可信段带原因标记", all(s.get("low_reason") for s in bad),
           str([s["low_reason"] for s in bad]))

    failed = [n for n, ok in RESULTS if not ok]
    print(f"\n总计 {len(RESULTS)} 条，通过 {len(RESULTS)-len(failed)}，失败 {len(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
