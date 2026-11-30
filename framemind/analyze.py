"""V0.3 分析调度：把视觉分析结果写入 segments + tasks，支持增量/重试/换模型重跑。"""
from __future__ import annotations

import json
from datetime import datetime

from . import vision
from .db import connect
from .search import get_video


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def task_status(video_id: str, model: str) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM tasks WHERE task_id=?", (f"vision:{video_id}",)
        ).fetchone()
    if not row:
        return None
    return {
        **dict(row),
        "stale_model": row["model"] != model,
        "segment_count": _count_segments(video_id),
    }


def _count_segments(video_id: str) -> int:
    with connect() as conn:
        return conn.execute(
            "SELECT COUNT(*) AS n FROM segments WHERE video_id=? AND objective IS NOT NULL",
            (video_id,),
        ).fetchone()["n"]


def analyze(video_id: str, model: str = vision.VISION_MODEL,
            force: bool = False, progress=None) -> dict:
    """分析单个视频的画面。默认跳过已分析（除非 force 或换模型）。"""
    v = get_video(video_id)
    if not v:
        return {"ok": False, "error": "视频不存在"}

    st = task_status(video_id, model)
    if not force and st and st["status"] == "done" and not st["stale_model"] and st["segment_count"] > 0:
        return {"ok": True, "skipped": True, "reason": "已分析且模型未变", "segments": st["segment_count"]}

    tid = f"vision:{video_id}"
    with connect() as conn:
        conn.execute(
            """INSERT INTO tasks(task_id,video_id,kind,status,model,updated_at)
               VALUES (?,?,'vision','running',?,?)
               ON CONFLICT(task_id) DO UPDATE SET status='running',model=excluded.model,error=NULL,updated_at=excluded.updated_at""",
            (tid, video_id, model, _now()),
        )
        conn.commit()

    try:
        if v.get("media_kind") == "image":
            result = vision.analyze_image(video_id, v["abs_path"], progress=progress, model=model)
        else:
            result = vision.analyze_video(video_id, v["abs_path"], v["duration_sec"],
                                          progress=progress, model=model)
        segs = result["segments"]
        with connect() as conn:
            # 旧模型/强制重跑：删掉本视频旧的视觉场景（保留 V0.2 转录行）
            conn.execute(
                "DELETE FROM segments WHERE video_id=? AND objective IS NOT NULL", (video_id,)
            )
            for s in segs:
                if s.get("error"):
                    continue
                conn.execute(
                    """INSERT INTO segments(video_id,start,end,objective,mood,edit_hint,frame,model,analysis_version,created_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (
                        video_id, s.get("start"), s.get("end"),
                        s.get("objective"), json.dumps(s.get("mood", []), ensure_ascii=False),
                        s.get("edit_hint"), s.get("frame"), model, 1, _now(),
                    ),
                )
            errs = [s for s in segs if s.get("error")]
            conn.execute(
                "UPDATE tasks SET status=?,error=?,updated_at=? WHERE task_id=?",
                ("done" if not errs else "partial",
                 "; ".join(s["error"] for s in errs)[:500] or None, _now(), tid),
            )
            conn.commit()
        return {"ok": True, "segments": len(segs) - len(errs), "errors": len(errs), "model": model}
    except Exception as e:  # noqa: BLE001
        with connect() as conn:
            conn.execute(
                "UPDATE tasks SET status='failed',error=?,updated_at=? WHERE task_id=?",
                (f"{type(e).__name__}: {e}", _now(), tid),
            )
            conn.commit()
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def pending(model: str = vision.VISION_MODEL, limit: int = 100) -> dict:
    """列出还没用当前模型分析过的视频（增量入口）。"""
    with connect() as conn:
        rows = conn.execute(
            """SELECT v.* FROM videos v
               LEFT JOIN tasks t ON t.task_id='vision:'||v.video_id
               WHERE t.status IS NULL OR t.status='failed' OR t.model<>?
               ORDER BY v.recorded_at DESC LIMIT ?""",
            (model, limit),
        ).fetchall()
        analyzed = conn.execute(
            "SELECT COUNT(*) AS n FROM tasks WHERE kind='vision' AND status='done'"
        ).fetchone()["n"]
    return {"pending": [dict(r) for r in rows], "analyzed_videos": analyzed}


def scene_timeline(video_id: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            """SELECT segment_id,start,end,objective,mood,edit_hint,frame,model
               FROM segments WHERE video_id=? AND objective IS NOT NULL
               ORDER BY start""",
            (video_id,),
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["mood"] = json.loads(d["mood"] or "[]")
        except json.JSONDecodeError:
            d["mood"] = []
        out.append(d)
    return out
