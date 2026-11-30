"""自动理解调度 + 统一内容层。

串联三件事（用户要的流水线）：
  扫描入库 → 自动理解（图片/画面 + 有音轨则转录）→ 合并成统一 content → 命名/搜索都基于它

- 断点续跑：已理解的素材跳过（除非 force）
- 对白过滤：低可信对白（幻觉/水印/重复）不进 content
- 不改原始素材；只写 segments / tasks / videos.content
"""
from __future__ import annotations

import threading
import uuid

from . import analyze, asr, dialogue, transcribe, vision
from .db import connect
from .scanner import _now


def _norm(root: str) -> str:
    from pathlib import Path
    return str(Path(root).expanduser().resolve()) if root else root


def _list_media(root: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT video_id, abs_path, current_name, media_kind, has_audio, duration_sec "
            "FROM videos WHERE root_path=? ORDER BY media_kind, recorded_at, abs_path",
            (_norm(root),)
        ).fetchall()
    return [dict(r) for r in rows]


def _trusted_dialogue(video_id: str) -> list[str]:
    """取该素材可信的对白（跨视频重复过滤）。"""
    with connect() as conn:
        rows = conn.execute(
            "SELECT segment_id, video_id, text FROM segments "
            "WHERE video_id=? AND kind='asr' AND text IS NOT NULL AND text != ''",
            (video_id,)
        ).fetchall()
    # 只用本素材的段做跨视频统计不够；再查全局同文本出现在几个视频
    segs = [dict(r) for r in rows]
    if not segs:
        return []
    texts = [s["text"].strip() for s in segs]
    with connect() as conn:
        for t in set(texts):
            n = conn.execute(
                "SELECT COUNT(DISTINCT video_id) AS n FROM segments "
                "WHERE kind='asr' AND text=?", (t,)
            ).fetchone()["n"]
            for s in segs:
                if s["text"].strip() == t:
                    s["_cross"] = n
    # 用全局跨视频数判定（filter_segments 只看传入段内的重复，看不到别处素材）
    good = []
    for s in segs:
        t = s["text"].strip()
        low, _ = dialogue.is_low_confidence(t, s.get("_cross", 0))
        if not low:
            good.append(t)
    return good


def build_content(video_id: str) -> dict:
    """把画面描述 + 可信对白合并成一句统一内容，写回 videos.content。"""
    with connect() as conn:
        vis = conn.execute(
            "SELECT objective FROM segments WHERE video_id=? AND kind='vision' "
            "AND objective IS NOT NULL AND objective != '' ORDER BY start LIMIT 6",
            (video_id,)
        ).fetchall()
        v = conn.execute("SELECT current_name, media_kind FROM videos WHERE video_id=?", (video_id,)).fetchone()
    objectives = [dict(r)["objective"] for r in vis]
    dialogue_lines = _trusted_dialogue(video_id)
    # 统一内容层：画面客观描述为主，可信对白作为补充
    parts = []
    if objectives:
        # 去重保序
        seen = set()
        for o in objectives:
            if o not in seen:
                seen.add(o)
                parts.append(o)
    if dialogue_lines:
        seen = set()
        d = []
        for line in dialogue_lines:
            if line not in seen:
                seen.add(line)
                d.append(line)
        parts.append("对话：" + "；".join(d[:4]))
    content = "。".join(parts)[:600]
    with connect() as conn:
        conn.execute("UPDATE videos SET content_text=?, updated_at=? WHERE video_id=?",
                     (content, _now(), video_id))
        conn.commit()
    return {"video_id": video_id, "content": content,
            "has_vision": bool(objectives), "dialogue_lines": len(dialogue_lines)}


def preview(root: str, force_vision: bool = False, force_asr: bool = False) -> dict:
    """预览会处理哪些素材（不执行）。"""
    media = _list_media(root)
    with connect() as conn:
        vision_done = {r["video_id"] for r in conn.execute(
            "SELECT DISTINCT video_id FROM tasks WHERE kind='vision' AND status='done'")}
        asr_done = {r["video_id"] for r in conn.execute(
            "SELECT DISTINCT video_id FROM segments WHERE kind='asr'")}
    todo_vision = [m for m in media if force_vision or m["video_id"] not in vision_done]
    todo_asr = [m for m in media if m["has_audio"] and (force_asr or m["video_id"] not in asr_done)]
    return {"root": root, "total": len(media),
            "images": sum(1 for m in media if m["media_kind"] == "image"),
            "videos": sum(1 for m in media if m["media_kind"] == "video"),
            "todo_vision": len(todo_vision), "todo_asr": len(todo_asr)}


_JOBS: dict[str, dict] = {}
_LOCK = threading.Lock()


def start(root: str, model: str = vision.VISION_MODEL, asr_model: str = "small",
          do_vision: bool = True, do_asr: bool = True,
          force_vision: bool = False, force_asr: bool = False) -> dict:
    """启动后台自动理解任务。返回 jobId。"""
    jid = uuid.uuid4().hex[:12]
    with _LOCK:
        _JOBS[jid] = {"id": jid, "root": root, "status": "queued", "progress": "排队中",
                      "progress_pct": 0, "done": 0, "total": 0, "failed": []}
    media = _list_media(root)

    def run() -> None:
        with connect() as conn:
            vision_done = {r["video_id"] for r in conn.execute(
                "SELECT DISTINCT video_id FROM tasks WHERE kind='vision' AND status='done'")}
            asr_done = {r["video_id"] for r in conn.execute(
                "SELECT DISTINCT video_id FROM segments WHERE kind='asr'")}
        targets = []
        for m in media:
            need_v = do_vision and (force_vision or m["video_id"] not in vision_done)
            need_a = do_asr and m["has_audio"] and (force_asr or m["video_id"] not in asr_done)
            if need_v or need_a:
                targets.append((m, need_v, need_a))
        with _LOCK:
            _JOBS[jid].update(status="running", total=len(targets),
                              progress=f"共 {len(targets)} 个待理解")
        failed: list[dict] = []
        for i, (m, need_v, need_a) in enumerate(targets, 1):
            def progress(pct, msg, i=i, m=m):
                overall = int(((i - 1) + pct / 100) / max(len(targets), 1) * 100)
                with _LOCK:
                    _JOBS[jid]["progress_pct"] = overall
                    _JOBS[jid]["progress"] = f"[{i}/{len(targets)}] {m['current_name']} · {msg}"
            try:
                if need_v:
                    analyze.analyze(m["video_id"], model, force=force_vision, progress=progress)
                if need_a:
                    # 复用 transcribe_file，写 sidecar 但不在这里入库；统一内容靠 build_content 读 sidecar 对白
                    result = transcribe.transcribe_file(m["abs_path"], model=asr_model, lang="zh",
                                                        force=False, progress=lambda p, msg: progress(p, msg))
                    _store_asr(m["video_id"], result, asr_model)
                build_content(m["video_id"])
                with _LOCK:
                    _JOBS[jid]["done"] += 1
            except Exception as e:  # noqa: BLE001
                failed.append({"video_id": m["video_id"], "name": m["current_name"],
                               "error": f"{type(e).__name__}: {e}"})
                with _LOCK:
                    _JOBS[jid]["failed"] = failed
        with _LOCK:
            _JOBS[jid].update(status="done", progress_pct=100, failed=failed,
                              progress=f"完成：成功 {len(targets)-len(failed)}，失败 {len(failed)}")

    threading.Thread(target=run, daemon=True).start()
    return {"ok": True, "jobId": jid, "total": len(media)}


def _store_asr(video_id: str, result: dict, model: str) -> int:
    """把转录对白写入 segments(kind='asr')，与 batch._store_segments 同构。"""
    rows = [
        (video_id, float(s["start"]), float(s["end"]), s["text"],
         None, None, None, None, None, f"whisper-{model}", 1, _now(), "asr", "zh")
        for s in result.get("segments", [])
    ]
    with connect() as conn:
        conn.execute("DELETE FROM segments WHERE video_id=? AND kind='asr'", (video_id,))
        if rows:
            conn.executemany(
                "INSERT INTO segments(video_id,start,end,text,speaker,objective,mood,"
                "edit_hint,frame,model,analysis_version,created_at,kind,lang) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        conn.commit()
    return len(rows)


def status(job_id: str) -> dict | None:
    with _LOCK:
        j = _JOBS.get(job_id)
        return dict(j) if j else None
