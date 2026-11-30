"""V0.5 确定性测试：图片入库 / 统一内容层 / 对白过滤入库 / schema 迁移。

运行：.venv/bin/python tests/test_v05.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

TMP = tempfile.mkdtemp(prefix="fm-v05-")
os.environ["FRAMEMIND_HOME"] = TMP
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from framemind import rename, search, understand  # noqa: E402
from framemind.db import connect, init_db  # noqa: E402

RESULTS = []


def record(name, ok, detail=""):
    RESULTS.append((name, ok))
    print(f"{'PASS' if ok else 'FAIL'} | {name}" + (f" | {detail}" if detail else ""), flush=True)


def seed():
    init_db()
    with connect() as c:
        c.execute("INSERT INTO roots(root_path,volume_uuid) VALUES('/r','v')")
        for vid, name, media, audio in [
            ("i1", "photo.jpg", "image", 0),
            ("v1", "clip.mp4", "video", 1),
        ]:
            c.execute(
                "INSERT INTO videos(video_id,root_path,volume_uuid,abs_path,original_name,"
                "current_name,size_bytes,recorded_at,media_kind,has_audio,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (vid, "/r", "v", f"/r/{name}", name, name, 1000, "2026-01-01T00:00:00",
                 media, audio, "2026-01-01"),
            )
        # 画面描述
        c.execute("INSERT INTO segments(video_id,start,end,objective,kind,created_at) "
                  "VALUES('v1',0,5,'汽车在戈壁滩行驶','vision','2026-01-01')")
        c.execute("INSERT INTO segments(video_id,start,end,objective,kind,created_at) "
                  "VALUES('i1',0,NULL,'雪山下的湖泊','vision','2026-01-01')")
        # 对白：一条可信 + 一条水印幻觉（跨视频重复）
        for vid, text in [("v1", "我们昨天去了赛里木湖"), ("v1", "字幕by索兰娅"),
                          ("i1", "字幕by索兰娅")]:
            c.execute("INSERT INTO segments(video_id,start,end,text,kind,lang,created_at) "
                      "VALUES(?,?,?,?,'asr','zh','2026-01-01')", (vid, 0, 3, text))
        c.commit()


def main():
    seed()

    # schema 迁移字段
    with connect() as c:
        cols = {r["name"] for r in c.execute("PRAGMA table_info(videos)")}
    record("videos 新增 media_kind/has_audio/content_text",
           all(k in cols for k in ("media_kind", "has_audio", "content_text")))

    # preview 区分图片/视频
    pv = understand.preview("/r")
    record("preview 统计图片视频", pv["images"] == 1 and pv["videos"] == 1, str(pv))

    # build_content：图片只有画面
    r1 = understand.build_content("i1")
    record("图片内容层=画面描述", "雪山" in r1["content"] and "对话" not in r1["content"],
           r1["content"])
    # 视频：画面 + 可信对白，幻觉被过滤
    r2 = understand.build_content("v1")
    record("视频内容层含可信对白", "赛里木湖" in r2["content"], r2["content"])
    record("内容层挡住水印幻觉", "索兰娅" not in r2["content"], r2["content"])

    # 搜索命中内容层
    s = search.search("赛里木湖", "/r")
    record("搜内容层命中视频", s["count"] == 1 and s["results"][0]["video_id"] == "v1",
           f"count={s['count']}")
    s = search.search("雪山下的湖泊", "/r")
    record("搜内容层命中图片", s["count"] == 1 and s["results"][0]["video_id"] == "i1",
           f"count={s['count']}")

    # rename 用统一内容层
    with connect() as c:
        vision, dialogue = rename._collect_context(c, "v1")
    record("命名摘要读统一内容层", "赛里木湖" in vision and "索兰娅" not in vision, vision[:80])

    failed = [n for n, ok in RESULTS if not ok]
    print(f"\n总计 {len(RESULTS)} 条，通过 {len(RESULTS)-len(failed)}，失败 {len(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
