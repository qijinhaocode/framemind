"""批量转录：对整个 root 下的视频逐个转录，并把对白写入 db.segments。

与 asr.py（单文件、结果只在 sidecar）不同，batch.py 负责：
  1. 按 root 列出所有视频，跳过已完成（sidecar .asr.json 模型/语言匹配）
  2. 逐个调 transcribe.transcribe_file()（复用缓存、进度、错误处理）
  3. 转录成功后把带时间戳的对白写入 segments 表，标记 kind='asr'
     —— 这是「全库对话时间线」的数据来源
  4. 后台线程 + job 轮询，单个失败不影响整体

不修改原始视频；sidecar 由 transcribe_file() 负责写。
"""
from __future__ import annotations

import threading
import uuid
from pathlib import Path

from . import transcribe
from .db import connect
from .scanner import _now

_JOBS: dict[str, dict] = {}
_LOCK = threading.Lock()


def _norm(root: str) -> str:
    """路径规范化：与 scanner 存库一致（/tmp → /private/tmp 等符号链接）。"""
    return str(Path(root).expanduser().resolve())


def _list_videos(root: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT video_id, abs_path, current_name, recorded_at FROM videos "
            "WHERE root_path=? ORDER BY recorded_at, abs_path", (_norm(root),)
        ).fetchall()
    return [dict(r) for r in rows]


def _has_transcript(video_id: str, model: str, lang: str) -> bool:
    """db 里已有该视频、该模型的对白行，则视为已转录。"""
    with connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM segments "
            "WHERE video_id=? AND kind='asr' AND model=?", (video_id, f"whisper-{model}")
        ).fetchone()
    # 语言不单独存，用 model 标记即可（换语言时应 force 重转）
    return row["n"] > 0


def _store_segments(video_id: str, result: dict, model: str, lang: str) -> int:
    """把转录对白写入 segments（先清旧 asr 行，保证幂等）。"""
    rows = [
        (video_id, float(s["start"]), float(s["end"]), s["text"],
         None, None, None, None, None,  # speaker, objective, mood, edit_hint, frame
         f"whisper-{model}", 1, _now(), "asr", lang)
        for s in result.get("segments", [])
    ]
    with connect() as conn:
        conn.execute(
            "DELETE FROM segments WHERE video_id=? AND kind='asr'", (video_id,)
        )
        if rows:
            conn.executemany(
                "INSERT INTO segments(video_id,start,end,text,speaker,objective,mood,"
                "edit_hint,frame,model,analysis_version,created_at,kind,lang) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                rows,
            )
        conn.commit()
    return len(rows)


def _filter(videos: list[dict], model: str, lang: str, force: bool,
            video_ids: set[str] | None) -> list[dict]:
    """筛选待转录：可选只处理指定 video_id（挑着跑），否则全库。"""
    pool = videos if not video_ids else [v for v in videos if v["video_id"] in video_ids]
    return [v for v in pool if force or not _has_transcript(v["video_id"], model, lang)]


def preview(root: str, model: str, lang: str, force: bool = False,
            video_ids: list[str] | None = None) -> dict:
    """列出本次会处理哪些视频（不执行），供前端预览。"""
    videos = _list_videos(root)
    vset = set(video_ids) if video_ids else None
    todo = _filter(videos, model, lang, force, vset)
    return {
        "root": root, "total": len(videos), "todo": len(todo),
        "skipped": len(videos) - len(todo), "model": model, "lang": lang,
        "scoped": len(vset) if vset else None,
        "files": [{"video_id": v["video_id"], "name": v["current_name"]} for v in todo],
    }


def start(root: str, model: str = "small", lang: str = "zh", force: bool = False,
          video_ids: list[str] | None = None) -> dict:
    """启动批量转录后台任务，返回 jobId。video_ids 不传则全库。"""
    jid = uuid.uuid4().hex[:12]
    vset = set(video_ids) if video_ids else None
    with _LOCK:
        _JOBS[jid] = {
            "id": jid, "root": root, "model": model, "lang": lang,
            "status": "queued", "progress": "排队中", "progress_pct": 0,
            "done": 0, "total": 0, "failed": [],
        }

    def run() -> None:
        videos = _list_videos(root)
        targets = _filter(videos, model, lang, force, vset)
        with _LOCK:
            _JOBS[jid].update(status="running", total=len(targets),
                              progress=f"共 {len(targets)} 个待转录")
        failed: list[dict] = []
        for i, v in enumerate(targets, 1):
            def progress(pct: int, msg: str, i=i, v=v) -> None:
                # 整体进度：第 i 个文件占 (i-1)/n ~ i/n
                overall = int(((i - 1) + pct / 100) / max(len(targets), 1) * 100)
                with _LOCK:
                    _JOBS[jid]["progress_pct"] = overall
                    _JOBS[jid]["progress"] = f"[{i}/{len(targets)}] {v['current_name']} · {msg}"
            try:
                result = transcribe.transcribe_file(
                    v["abs_path"], model=model, lang=lang,
                    out_dir=None, force=False, progress=progress,
                )
                nseg = _store_segments(v["video_id"], result, model, lang)
                with _LOCK:
                    _JOBS[jid]["done"] += 1
            except Exception as e:  # noqa: BLE001
                failed.append({"video_id": v["video_id"], "name": v["current_name"],
                               "error": f"{type(e).__name__}: {e}"})
                with _LOCK:
                    _JOBS[jid]["failed"] = failed

        with _LOCK:
            _JOBS[jid].update(
                status="done", progress_pct=100,
                progress=f"完成：成功 {len(targets)-len(failed)}，失败 {len(failed)}",
                failed=failed,
            )

    threading.Thread(target=run, daemon=True).start()
    return {"ok": True, "jobId": jid,
            "total": len(_filter(_list_videos(root), model, lang, force, vset))}


def status(job_id: str) -> dict | None:
    with _LOCK:
        j = _JOBS.get(job_id)
        return dict(j) if j else None
