"""语音转录任务调度：后台线程 + 状态轮询（网页 API 用）。

设计：转录耗时（数十秒到数分钟），不能阻塞 HTTP。
每个任务一个 job_id，状态存内存；结果与 sidecar 落盘，重启后能从文件恢复。
"""
from __future__ import annotations

import threading
import uuid

from . import transcribe

_JOBS: dict[str, dict] = {}
_LOCK = threading.Lock()


def _new_job(path: str, model: str, lang: str, out_dir: str | None, force: bool) -> str:
    jid = uuid.uuid4().hex[:12]
    with _LOCK:
        _JOBS[jid] = {
            "id": jid, "path": path, "model": model, "lang": lang,
            "status": "queued", "progress": "排队中", "progress_pct": 0,
            "result": None, "error": None,
        }
    return jid


def start(path: str, model: str = "small", lang: str = "zh",
          out_dir: str | None = None, force: bool = False) -> dict:
    """启动后台转录，立即返回 {jobId}。"""
    jid = _new_job(path, model, lang, out_dir, force)

    def run() -> None:
        def progress(pct: int, msg: str) -> None:
            with _LOCK:
                _JOBS[jid]["status"] = "running"
                _JOBS[jid]["progress_pct"] = pct
                _JOBS[jid]["progress"] = msg

        try:
            with _LOCK:
                _JOBS[jid]["status"] = "running"
                _JOBS[jid]["progress"] = "准备中"
            result = transcribe.transcribe_file(
                path, model=model, lang=lang, out_dir=out_dir,
                force=force, progress=progress,
            )
            with _LOCK:
                _JOBS[jid].update(status="done", progress="完成", progress_pct=100, result=result)
        except Exception as e:  # noqa: BLE001
            with _LOCK:
                _JOBS[jid].update(
                    status="failed",
                    progress="失败",
                    error=f"{type(e).__name__}: {e}",
                )

    threading.Thread(target=run, daemon=True).start()
    return {"ok": True, "jobId": jid}


def status(job_id: str) -> dict | None:
    with _LOCK:
        j = _JOBS.get(job_id)
        if not j:
            return None
        return {
            "id": j["id"], "status": j["status"], "progress": j["progress"],
            "progress_pct": j.get("progress_pct", 0),
            "error": j["error"], "path": j["path"], "model": j["model"],
            "has_result": j["result"] is not None,
        }


def result(job_id: str) -> dict | None:
    with _LOCK:
        j = _JOBS.get(job_id)
        if not j:
            return None
        if j["status"] != "done" or j["result"] is None:
            return {"ok": False, "status": j["status"], "error": j["error"]}
        return j["result"]
