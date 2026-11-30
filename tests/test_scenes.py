"""FrameMind V0.3 场景级搜索确定性自测。

运行：.venv/bin/python tests/test_scenes.py
用临时 DB 插入模拟片段，验证 FTS5 trigram / 短词 LIKE 兜底 / AND / 时间戳返回。
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="framemind-scenes-"))
os.environ["FRAMEMIND_HOME"] = str(TMP / "home")
sys.path.insert(0, str(ROOT))

from framemind import search  # noqa: E402
from framemind.db import connect, init_db  # noqa: E402

RESULTS = []


def record(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'} | {name}" + (f" | {detail}" if detail else ""))


def seed() -> None:
    init_db()
    with connect() as conn:
        for vid, name in [("v1", "001_大海道_汽车驶入戈壁.mp4"),
                          ("v2", "002_大海道_骆驼刺特写.mp4"),
                          ("v3", "003_欣姐_大红衣服.mp4")]:
            conn.execute(
                """INSERT INTO videos(video_id,root_path,volume_uuid,abs_path,
                       original_name,current_name,size_bytes,recorded_at,time_source)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (vid, "/root", "vol", f"/root/{name}", name, name, 1000,
                 "2026-10-15T10:30:00", "filename"),
            )
        segs = [
            ("v1", 0.0, 35.0, "汽车在戈壁公路上行驶", '["荒凉","自由"]', "开场过渡镜头", "/f/v1_0.jpg"),
            ("v1", 35.0, 90.0, "欣姐和MAX在车内讨论前往无人区的距离", '["平静"]', "环境铺垫", "/f/v1_1.jpg"),
            ("v2", 0.0, 12.0, "骆驼刺的特写镜头", '["荒凉"]', "空镜插入", "/f/v2_0.jpg"),
            ("v3", 0.0, 20.0, "欣姐说自己小时候喜欢穿大红色衣服", '["怀旧"]', "人物采访", "/f/v3_0.jpg"),
        ]
        for vid, start, end, obj, mood, hint, frame in segs:
            conn.execute(
                """INSERT INTO segments(video_id,start,end,objective,mood,edit_hint,
                       frame,model,analysis_version,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (vid, start, end, obj, mood, hint, frame, "qwen2.5vl:7b", 1, "2026-11-20"),
            )
        conn.commit()


def main() -> int:
    seed()

    # 1 长词走 FTS5 trigram，命中具体片段并返回时间戳
    hit = search.search_scenes("戈壁公路")
    ok = hit["count"] == 1 and hit["results"][0]["start"] == 0.0 and hit["results"][0]["end"] == 35.0
    record("1 长词FTS命中片段时间戳", ok,
           f"count={hit['count']} note={hit['note']} first={hit['results'][0] if hit['results'] else None}")

    # 2 短词走 LIKE 兜底：欣姐（2字）命中 v1_1 + v3
    hit = search.search_scenes("欣姐")
    vids = {r["video_id"] for r in hit["results"]}
    record("2 短词LIKE兜底命中", hit["count"] == 2 and vids == {"v1", "v3"} and hit["note"] == "短词走 LIKE 兜底",
           f"count={hit['count']} vids={sorted(vids)} note={hit['note']}")

    # 3 AND 混合：长词『无人区』FTS + 短词『欣姐』LIKE → 只剩 v1_1
    hit = search.search_scenes("无人区 AND 欣姐")
    vids = [(r["video_id"], r["start"]) for r in hit["results"]]
    record("3 长短词AND查询", hit["count"] == 1 and vids == [("v1", 35.0)],
           f"count={hit['count']} hits={vids}")

    # 4 短词在 mood JSON 里也能命中（荒凉 2字）
    hit = search.search_scenes("荒凉")
    vids = {r["video_id"] for r in hit["results"]}
    record("4 mood字段短词命中", hit["count"] == 2 and vids == {"v1", "v2"},
           f"count={hit['count']} vids={sorted(vids)}")

    # 5 返回结构：mood 解析为 list，frame/objective/edit_hint 齐全
    hit = search.search_scenes("骆驼刺")
    d = hit["results"][0] if hit["results"] else {}
    ok = (hit["count"] == 1 and isinstance(d.get("mood"), list)
          and "荒凉" in d.get("mood", []) and d.get("frame") == "/f/v2_0.jpg"
          and d.get("objective") == "骆驼刺的特写镜头"
          and d.get("edit_hint") == "空镜插入")
    record("5 返回结构完整", ok, f"result={d}")

    # 6 video_id 过滤
    hit = search.search_scenes("欣姐", video_id="v3")
    record("6 video_id过滤", hit["count"] == 1 and hit["results"][0]["video_id"] == "v3",
           f"count={hit['count']}")

    # 7 空查询
    hit = search.search_scenes("   ")
    record("7 空查询", hit["count"] == 0 and hit["note"] == "空查询", f"note={hit['note']}")

    failed = [r for r in RESULTS if not r[1]]
    print(f"\n总计 {len(RESULTS)} 条，通过 {len(RESULTS) - len(failed)}，失败 {len(failed)}")
    print(f"临时目录：{TMP}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
