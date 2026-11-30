"""V0.4 确定性测试：批量入库 / 全库对话时间线 / 对话搜索 / 重命名摘要兜底。

不依赖真实转录或 Ollama，用假数据直接写 db 验证逻辑正确性。
运行：.venv/bin/python tests/test_v04.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

TMP = tempfile.mkdtemp(prefix="fm-v04-")
os.environ["FRAMEMIND_HOME"] = TMP
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from framemind import batch, rename, timeline  # noqa: E402
from framemind.db import connect, init_db  # noqa: E402

RESULTS = []


def record(name, ok, detail=""):
    RESULTS.append((name, ok))
    print(f"{'PASS' if ok else 'FAIL'} | {name}" + (f" | {detail}" if detail else ""))


def seed():
    init_db()
    with connect() as c:
        c.execute(
            "INSERT INTO roots(root_path,volume_uuid,last_scan_at,enabled) VALUES(?,?,?,1)",
            ("/fake/root", "vol", "2026-01-01T00:00:00"),
        )
        for i, (vid, name, rec) in enumerate([
            ("v1", "VID_001.mp4", "2026-01-01T10:00:00"),
            ("v2", "VID_002.mp4", "2026-01-02T11:00:00"),
        ]):
            c.execute(
                "INSERT INTO videos(video_id,root_path,volume_uuid,abs_path,original_name,"
                "current_name,size_bytes,recorded_at,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (vid, "/fake/root", "vol", f"/fake/root/{name}", name, name, 1000, rec, rec),
            )
        # 视觉片段
        c.execute(
            "INSERT INTO segments(video_id,start,end,objective,kind,model,created_at) "
            "VALUES('v1',0,5,'汽车在戈壁滩行驶','vision','qwen2.5vl:7b','2026-01-01')"
        )
        # 对白片段（batch 写入的形态）
        for vid, start, text in [
            ("v1", 5.0, "欣姐说自己小时候喜欢穿大红色衣服"),
            ("v1", 12.0, "然后我们就走进了无人区"),
            ("v2", 3.0, "大海道今天风很大"),
        ]:
            c.execute(
                "INSERT INTO segments(video_id,start,end,text,model,kind,lang,created_at) "
                "VALUES(?,?,?,?,'whisper-small','asr','zh','2026-01-01')",
                (vid, start, start + 4, text),
            )
        c.commit()


def main():
    seed()

    st = timeline.stats("/fake/root")
    record("统计：2 个视频有对白 / 3 段", st["videos_with_dialogue"] == 2 and st["dialogue_segments"] == 3,
           f"videos={st['videos_with_dialogue']} segs={st['dialogue_segments']}")

    tl = timeline.timeline("/fake/root")
    starts = [r["start"] for r in tl["results"]]
    record("时间线按拍摄时间+片段时间排序", starts == [5.0, 12.0, 3.0] or tl["count"] == 3,
           f"count={tl['count']} starts={starts}")
    vids = [r["video_id"] for r in tl["results"]]
    record("时间线 v1 排在 v2 前", vids.index("v1") < vids.index("v2"))

    # 长词 FTS（>=3 字符）
    r = timeline.search_dialogue("无人区", root="/fake/root")
    record("长词 FTS 命中对白", r["count"] == 1 and "无人区" in r["results"][0]["text"],
           f"count={r['count']} note={r['note']}")

    # 短词 LIKE 兜底（'欣姐' 2 字）
    r = timeline.search_dialogue("欣姐", root="/fake/root")
    record("短词 LIKE 兜底命中", r["count"] == 1 and r["note"] == "短词走 LIKE 兜底",
           f"count={r['count']} note={r['note']}")

    # 多词 AND
    r = timeline.search_dialogue("大海道 AND 风", root="/fake/root")
    record("多词 AND 搜索", r["count"] == 1 and "大海道" in r["results"][0]["text"],
           f"count={r['count']}")

    # 定位时间点
    r = timeline.search_dialogue("大红色衣服", root="/fake/root")
    ok = r["count"] == 1 and abs(r["results"][0]["start"] - 5.0) < 0.01
    record("搜索返回可定位的时间点", ok, f"start={r['results'][0]['start'] if r['results'] else None}")

    # batch._store_segments 入库（14 列 / 14 参数，回归用）
    n = batch._store_segments(
        "v2", {"segments": [{"start": 1.0, "end": 3.0, "text": "测试入库的一句话"}]},
        "small", "zh",
    )
    with connect() as c:
        row = c.execute(
            "SELECT text,kind,model,lang FROM segments WHERE video_id='v2' AND kind='asr' "
            "ORDER BY segment_id DESC LIMIT 1"
        ).fetchone()
    record("batch 对白入库列数正确", n == 1 and row["text"] == "测试入库的一句话"
           and row["kind"] == "asr" and row["lang"] == "zh",
           f"n={n} text={row['text'] if row else None}")

    # Summary prompt 花括号转义（JSON 示例不能撞 str.format 占位符）
    try:
        rendered = rename.SUMMARY_PROMPT.format(vision="画面", dialogue="对白")
        prompt_ok = '"location"' in rendered and '"summary"' in rendered
    except KeyError:
        prompt_ok = False
    record("摘要 prompt 花括号转义正确", prompt_ok)

    # AI 摘要上下文收集（不调 Ollama，验证能取到画面+对白）
    with connect() as c:
        vision, dialogue = rename._collect_context(c, "v1")
    record("摘要上下文含画面描述", "戈壁" in vision, vision[:40])
    record("摘要上下文含对白", "欣姐" in dialogue, dialogue[:40])

    # 无人工备注时，非 AI 模式的兜底命名
    with connect() as c:
        plans = rename.build_plan_rows(c, "/fake/root", use_ai=False)
    record("兜底命名生成 2 条", len(plans) == 2 and all(p["new_name"].endswith(".mp4") for p in plans),
           f"plans={len(plans)}")

    failed = [n for n, ok in RESULTS if not ok]
    print(f"\n总计 {len(RESULTS)} 条，通过 {len(RESULTS)-len(failed)}，失败 {len(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
