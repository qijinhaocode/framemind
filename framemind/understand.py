"""自动理解调度 + 统一内容层。

串联三件事（用户要的流水线）：
  扫描入库 → 自动理解（图片/画面 + 有音轨则转录）→ 合并成统一 content → 命名/搜索都基于它

- 断点续跑：素材级完成状态在 tasks/segments；job 级进度/参数落库 understand_jobs。
- 中断机制：cancel 请求写库，worker 只在素材边界检查（优雅停止，不硬杀线程）。
- 服务重启：残留 queued/running 的 job 标记 interrupted，前端提示「继续上次」。
- 对白过滤：低可信对白（幻觉/水印/重复）不进 content。
- 不改原始素材；只写 segments / tasks / videos.content / understand_jobs。
"""
from __future__ import annotations

import json
import threading
import uuid

from . import analyze, dialogue, transcribe, vision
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
    objectives = [dict(r)["objective"] for r in vis]
    dialogue_lines = _trusted_dialogue(video_id)
    parts = []
    if objectives:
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


# ---------- job 级记忆（落库） ----------

_PERSIST_COLS = {
    "root", "params_json", "status", "done", "total", "progress_pct",
    "progress", "failed_json", "cancel_req", "created_at", "updated_at", "finished_at",
}


def _job_from_row(row) -> dict:
    d = dict(row)
    try:
        d["params"] = json.loads(d.pop("params_json") or "{}")
    except (ValueError, TypeError):
        d["params"] = {}
    try:
        d["failed"] = json.loads(d.pop("failed_json") or "[]")
    except (ValueError, TypeError):
        d["failed"] = []
    return d


def status(job_id: str) -> dict | None:
    """从 DB 读 job 状态（服务重启后仍可查）。"""
    with connect() as conn:
        row = conn.execute("SELECT * FROM understand_jobs WHERE job_id=?", (job_id,)).fetchone()
    return _job_from_row(row) if row else None


def latest(root: str = "") -> dict | None:
    """最近一个 job（前端刷新后恢复轮询用）。"""
    with connect() as conn:
        # created_at 是秒级，同一秒插入的多个 job 靠它排不出先后 → 用 rowid（插入顺序）
        if root:
            row = conn.execute(
                "SELECT * FROM understand_jobs WHERE root=? ORDER BY rowid DESC LIMIT 1",
                (_norm(root),)
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM understand_jobs ORDER BY rowid DESC LIMIT 1"
            ).fetchone()
    return _job_from_row(row) if row else None


def _persist(job_id: str, **fields) -> None:
    fields = {k: v for k, v in fields.items() if k in _PERSIST_COLS}
    if not fields:
        return
    fields["updated_at"] = _now()
    sets = ",".join(f"{k}=?" for k in fields)
    with connect() as conn:
        conn.execute(f"UPDATE understand_jobs SET {sets} WHERE job_id=?",
                     (*fields.values(), job_id))
        conn.commit()


def recover_stale() -> int:
    """服务启动时把上次残留的活跃 job 标为 interrupted（线程已随进程消失）。"""
    with connect() as conn:
        rows = conn.execute(
            "SELECT job_id, done, total FROM understand_jobs WHERE status IN ('queued','running')"
        ).fetchall()
        for r in rows:
            conn.execute(
                "UPDATE understand_jobs SET status='interrupted', progress=?, updated_at=? "
                "WHERE job_id=?",
                (f"服务重启中断：已完成 {r['done']}/{r['total']}，点「继续上次」从断点续跑",
                 _now(), r["job_id"]),
            )
        conn.commit()
    return len(rows)


_ACTIVE: dict[str, dict] = {}   # jid -> {"root":..., "thread": Thread}
_LOCK = threading.Lock()


def _is_cancelled(job_id: str) -> bool:
    with connect() as conn:
        row = conn.execute("SELECT cancel_req FROM understand_jobs WHERE job_id=?", (job_id,)).fetchone()
    return bool(row and row["cancel_req"])


def cancel(job_id: str) -> dict:
    """请求优雅停止：只写标志，worker 在素材边界检查后收尾。"""
    st = status(job_id)
    if not st:
        return {"ok": False, "error": "任务不存在"}
    if st["status"] in ("done", "cancelled"):
        return {"ok": False, "error": f"任务已 {st['status']}"}
    _persist(job_id, cancel_req=1, progress="正在停止：当前素材完成后即停止…")
    return {"ok": True, "jobId": job_id}


def resume(job_id: str) -> dict:
    """从断点续跑：读旧 job 参数重启一个 job，已完成素材自动跳过。"""
    st = status(job_id)
    if not st:
        return {"ok": False, "error": "任务不存在"}
    if st["status"] in ("queued", "running"):
        return {"ok": False, "error": "任务仍在运行，无需继续", "jobId": job_id}
    p = st.get("params") or {}
    return start(
        st["root"],
        model=p.get("model", vision.VISION_MODEL),
        asr_model=p.get("asr_model", "small"),
        do_vision=p.get("do_vision", True),
        do_asr=p.get("do_asr", True),
        force_vision=p.get("force_vision", False),
        force_asr=p.get("force_asr", False),
        resumed_from=job_id,
    )


def start(root: str, model: str = vision.VISION_MODEL, asr_model: str = "small",
          do_vision: bool = True, do_asr: bool = True,
          force_vision: bool = False, force_asr: bool = False,
          resumed_from: str = "") -> dict:
    """启动后台自动理解任务。返回 jobId。"""
    norm = _norm(root)
    with _LOCK:
        for jid, meta in _ACTIVE.items():
            t = meta.get("thread")
            if meta.get("root") == norm and t and t.is_alive():
                return {"ok": False, "error": "该文件夹已有任务在运行", "jobId": jid}

    jid = uuid.uuid4().hex[:12]
    params = {"model": model, "asr_model": asr_model, "do_vision": do_vision,
              "do_asr": do_asr, "force_vision": force_vision, "force_asr": force_asr,
              "resumed_from": resumed_from}
    now = _now()
    with connect() as conn:
        conn.execute(
            "INSERT INTO understand_jobs(job_id,root,params_json,status,progress,done,total,"
            "progress_pct,failed_json,cancel_req,created_at,updated_at) "
            "VALUES (?,?,?,'queued','排队中',0,0,0,'[]',0,?,?)",
            (jid, norm, json.dumps(params, ensure_ascii=False), now, now),
        )
        conn.commit()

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
        total = len(targets)
        _persist(jid, status="running", total=total,
                 progress=f"共 {total} 个待理解" if total else "没有待理解素材")
        if not total:
            _persist(jid, status="done", progress="没有待理解素材", progress_pct=100,
                     finished_at=_now())
            with _LOCK:
                _ACTIVE.pop(jid, None)
            return

        done_count = 0
        failed: list[dict] = []
        stopped = False
        for i, (m, need_v, need_a) in enumerate(targets, 1):
            if _is_cancelled(jid):
                stopped = True
                break

            # 两种回调签名：vision 是 progress(cur, total, seg)；transcribe 是 progress(pct, msg)
            def _set(frac, note, i=i, m=m):
                overall = min(99, max(0, int(((i - 1) + frac) / total * 100)))
                _persist(jid, progress_pct=overall,
                         progress=f"[{i}/{total}] {m['current_name']} · {note}")

            def vision_progress(cur, total_seg, seg, i=i, m=m):
                _set(cur / max(total_seg, 1), f"画面理解 {cur}/{total_seg}", i, m)

            def asr_progress(pct, msg, i=i, m=m):
                _set(max(0, min(100, pct)) / 100, msg, i, m)

            try:
                ar = analyze.analyze(m["video_id"], model, force=force_vision,
                                     progress=vision_progress) if need_v else {"ok": True}
                if need_v and not ar.get("ok"):
                    raise RuntimeError(f"画面理解失败：{ar.get('error', '未知')}")
                if need_a:
                    result = transcribe.transcribe_file(
                        m["abs_path"], model=asr_model, lang="zh", force=False,
                        progress=asr_progress)
                    _store_asr(m["video_id"], result, asr_model)
                build_content(m["video_id"])
                done_count += 1
            except Exception as e:  # noqa: BLE001
                failed.append({"video_id": m["video_id"], "name": m["current_name"],
                               "error": f"{type(e).__name__}: {e}"})
            # 每个素材结束都主动落进度（不只靠回调），保证进度条持续推进
            _persist(jid, done=done_count,
                     progress_pct=min(99, int(i / total * 100)),
                     progress=f"[{i}/{total}] {m['current_name']} · "
                              f"{'失败' if failed and failed[-1]['video_id'] == m['video_id'] else '完成'}",
                     failed_json=json.dumps(failed, ensure_ascii=False))

        # 收尾补齐：取消可能发生在素材已写 segments 但还没合成 content 的瞬间；
        # 续跑时这类素材会被跳过，这里统一补一次（纯 DB 操作，很快）。
        for m in media:
            vid = m["video_id"]
            with connect() as conn:
                has = conn.execute(
                    "SELECT 1 FROM segments WHERE video_id=? LIMIT 1", (vid,)
                ).fetchone()
                empty = conn.execute(
                    "SELECT content_text FROM videos WHERE video_id=?", (vid,)
                ).fetchone()
            if has and empty and not empty["content_text"]:
                build_content(vid)

        if stopped:
            _persist(jid, status="cancelled", progress_pct=int(done_count / total * 100),
                     progress=f"已停止：完成 {done_count}/{total}，失败 {len(failed)}。点「继续上次」从断点续跑",
                     finished_at=_now())
        else:
            _persist(jid, status="done", progress_pct=100, finished_at=_now(),
                     progress=f"完成：成功 {total - len(failed)}，失败 {len(failed)}")
        with _LOCK:
            _ACTIVE.pop(jid, None)

    t = threading.Thread(target=run, name=f"understand-{jid}", daemon=True)
    with _LOCK:
        _ACTIVE[jid] = {"root": norm, "thread": t}
    t.start()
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
