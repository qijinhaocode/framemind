from __future__ import annotations

import secrets
import subprocess
from pathlib import Path

from fastapi import BackgroundTasks, Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from . import analyze, asr, batch, rename, scanner, search, timeline, understand, vision
from .config import DB_PATH
from .db import connect, init_db
from .picker import pick_file, pick_folder

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"
TOKEN = secrets.token_hex(24)

app = FastAPI(title="FrameMind V0.1", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.on_event("startup")
def startup() -> None:
    init_db()
    understand.recover_stale()  # 上次服务重启残留的活跃 job 标为 interrupted


def require_token(request: Request) -> None:
    if request.headers.get("x-framemind-token") != TOKEN:
        raise HTTPException(status_code=403, detail="token 无效（请刷新页面）")


@app.get("/", response_class=HTMLResponse)
def index():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    return html.replace(
        "</head>", f'<meta name="framemind-token" content="{TOKEN}"></head>'
    )


@app.get("/api/status")
def status():
    try:
        ver = subprocess.run(
            ["ffprobe", "-version"], capture_output=True, text=True, timeout=5
        ).stdout.splitlines()[0]
    except (OSError, IndexError, subprocess.TimeoutExpired):
        ver = "ffprobe 未找到"
    with connect() as conn:
        total = conn.execute("SELECT COUNT(*) AS n FROM videos").fetchone()["n"]
        roots = [dict(r) for r in conn.execute("SELECT * FROM roots ORDER BY root_path")]
        runs = [dict(r) for r in conn.execute(
            "SELECT * FROM scan_runs ORDER BY run_id DESC LIMIT 5"
        )]
    return {
        "ffprobe": ver,
        "db_path": str(DB_PATH),
        "total_videos": total,
        "roots": roots,
        "recent_runs": runs,
    }


@app.post("/api/picker")
def api_picker(request: Request):
    require_token(request)
    return pick_folder()


@app.post("/api/scan")
def api_scan(request: Request, body: dict = Body(...)):
    require_token(request)
    root = str(body.get("root", "")).strip()
    if not root:
        raise HTTPException(400, "缺少 root")
    return scanner.scan(root, write_json=bool(body.get("writeJson", True)))


@app.get("/api/videos")
def api_videos(root: str = "", q: str = "", limit: int = 200, offset: int = 0):
    if q.strip():
        return search.search(q, root or None, limit)
    return search.list_videos(root or None, limit, offset)


@app.get("/api/video/{video_id}")
def api_video(video_id: str):
    v = search.get_video(video_id)
    if not v:
        raise HTTPException(404, "视频不存在")
    return v


@app.post("/api/video/{video_id}/notes")
def api_notes(video_id: str, request: Request, body: dict = Body(...)):
    require_token(request)
    with connect() as conn:
        row = conn.execute("SELECT * FROM videos WHERE video_id=?", (video_id,)).fetchone()
        if not row:
            raise HTTPException(404, "视频不存在")
        conn.execute(
            "UPDATE videos SET manual_notes=?, manual_tags=?, updated_at=? WHERE video_id=?",
            (
                str(body.get("notes", "")), str(body.get("tags", "")),
                scanner._now(), video_id,
            ),
        )
        conn.commit()
        updated = conn.execute("SELECT * FROM videos WHERE video_id=?", (video_id,)).fetchone()
    sidecar = updated["abs_path"] + ".json"
    if Path(sidecar).exists():
        scanner.write_sidecar(updated)
    return dict(updated)


@app.post("/api/sha256")
def api_sha256(request: Request, body: dict = Body(...)):
    require_token(request)
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM videos WHERE video_id=?", (body.get("videoId"),)
        ).fetchone()
    if not row:
        raise HTTPException(404, "视频不存在")
    digest = scanner.full_sha256(row["abs_path"])
    with connect() as conn:
        conn.execute(
            "UPDATE videos SET sha256=?, updated_at=? WHERE video_id=?",
            (digest, scanner._now(), row["video_id"]),
        )
        conn.commit()
    return {"video_id": row["video_id"], "sha256": digest}


@app.post("/api/rename/preview")
def api_rename_preview(request: Request, body: dict = Body(...)):
    require_token(request)
    root = str(body.get("root", "")).strip()
    if not root:
        raise HTTPException(400, "缺少 root")
    return rename.preview(root, use_ai=bool(body.get("useAi", False)))


@app.post("/api/rename/apply")
def api_rename_apply(request: Request, body: dict = Body(...)):
    require_token(request)
    ids = [int(x) for x in body.get("planIds", []) if str(x).isdigit()]
    return rename.apply(ids)


@app.post("/api/rename/undo")
def api_rename_undo(request: Request, body: dict = Body(...)):
    require_token(request)
    try:
        pid = int(body.get("planId"))
    except (TypeError, ValueError):
        raise HTTPException(400, "缺少 planId")
    return rename.undo(pid)


# ---------- V0.3 视觉分析 ----------

@app.get("/api/scenes/search")
def api_scenes_search(q: str = "", videoId: str = "", root: str = "", limit: int = 100):
    """场景级搜索：命中具体片段并返回时间点。"""
    if not q.strip():
        return {"query": q, "count": 0, "results": []}
    return search.search_scenes(q, video_id=videoId or None, root=root or None, limit=limit)


@app.get("/api/video/{video_id}/scenes")
def api_scenes(video_id: str):
    return analyze.scene_timeline(video_id)


@app.get("/api/video/{video_id}/analyze/status")
def api_analyze_status(video_id: str):
    return analyze.task_status(video_id, vision.VISION_MODEL) or {"status": "none"}


@app.post("/api/video/{video_id}/analyze")
def api_analyze(video_id: str, request: Request, background: BackgroundTasks,
                body: dict | None = Body(default=None)):
    """启动视觉分析（后台执行，前端轮询 status）。默认跳过已分析。"""
    require_token(request)
    body = body or {}
    model = str(body.get("model") or vision.VISION_MODEL)
    force = bool(body.get("force", False))
    if not search.get_video(video_id):
        raise HTTPException(404, "视频不存在")
    background.add_task(analyze.analyze, video_id, model, force)
    return {"ok": True, "queued": True, "video_id": video_id, "model": model, "force": force}


@app.get("/api/analyze/pending")
def api_analyze_pending():
    """增量入口：列出未用当前模型分析过的视频。"""
    return analyze.pending()


@app.get("/api/frame")
def api_frame(video_id: str, segment_id: int):
    """返回场景代表帧缩略图。路径从 DB 反查，避免任意文件读取。"""
    with connect() as conn:
        row = conn.execute(
            "SELECT frame FROM segments WHERE video_id=? AND segment_id=?",
            (video_id, segment_id),
        ).fetchone()
    if not row or not row["frame"] or not Path(row["frame"]).is_file():
        raise HTTPException(404, "缩略图不存在")
    return FileResponse(row["frame"], media_type="image/jpeg")


# ---------- 语音转录（V0.2） ----------

@app.post("/api/picker/file")
def api_picker_file(request: Request):
    require_token(request)
    return pick_file()


@app.post("/api/transcribe")
def api_transcribe(request: Request, body: dict = Body(...)):
    """启动语音转录（后台线程），返回 jobId 供轮询。"""
    require_token(request)
    path = str(body.get("path", "")).strip()
    if not path:
        raise HTTPException(400, "缺少 path")
    if not Path(path).expanduser().is_file():
        raise HTTPException(400, f"文件不存在：{path}")
    return asr.start(
        path,
        model=str(body.get("model") or "small"),
        lang=str(body.get("lang") or "zh"),
        out_dir=(str(body["outDir"]) if body.get("outDir") else None),
        force=bool(body.get("force", False)),
    )


@app.get("/api/transcribe/status")
def api_transcribe_status(jobId: str = ""):
    st = asr.status(jobId)
    if not st:
        raise HTTPException(404, "任务不存在")
    return st


@app.get("/api/transcribe/result")
def api_transcribe_result(jobId: str = ""):
    r = asr.result(jobId)
    if not r:
        raise HTTPException(404, "任务不存在")
    return r


# ---------- V0.4 批量转录 / 全库对话时间线 ----------

@app.get("/api/batch/preview")
def api_batch_preview(root: str = "", model: str = "small", lang: str = "zh",
                      force: bool = False, videoIds: str = ""):
    if not root:
        raise HTTPException(400, "缺少 root")
    ids = [x for x in videoIds.split(",") if x] if videoIds else None
    return batch.preview(root, model, lang, force, ids)


@app.post("/api/batch/start")
def api_batch_start(request: Request, body: dict = Body(...)):
    require_token(request)
    root = str(body.get("root", "")).strip()
    if not root:
        raise HTTPException(400, "缺少 root")
    ids = body.get("videoIds")
    ids = [str(x) for x in ids] if isinstance(ids, list) and ids else None
    return batch.start(root, model=str(body.get("model") or "small"),
                       lang=str(body.get("lang") or "zh"),
                       force=bool(body.get("force", False)), video_ids=ids)


@app.get("/api/batch/status")
def api_batch_status(jobId: str = ""):
    st = batch.status(jobId)
    if not st:
        raise HTTPException(404, "任务不存在")
    return st


@app.get("/api/timeline/stats")
def api_timeline_stats(root: str = ""):
    return timeline.stats(root or None)


@app.get("/api/timeline")
def api_timeline(root: str = "", videoId: str = "", limit: int = 500):
    return timeline.timeline(root or None, limit, videoId or None)


@app.get("/api/timeline/search")
def api_timeline_search(q: str = "", root: str = "", videoId: str = "", limit: int = 100):
    if not q.strip():
        return {"query": q, "count": 0, "results": []}
    return timeline.search_dialogue(q, root or None, videoId or None, limit)


@app.get("/api/rename/summary")
def api_rename_summary(videoId: str):
    """单个视频的 AI 摘要预览（调试/单条用）。"""
    return rename.ai_summary(videoId)


# ---------- V0.5 自动理解 + 统一内容层 ----------

@app.get("/api/understand/preview")
def api_understand_preview(root: str = "", forceVision: bool = False, forceAsr: bool = False):
    if not root:
        raise HTTPException(400, "缺少 root")
    return understand.preview(root, force_vision=forceVision, force_asr=forceAsr)


@app.post("/api/understand/start")
def api_understand_start(request: Request, body: dict = Body(...)):
    require_token(request)
    root = str(body.get("root", "")).strip()
    if not root:
        raise HTTPException(400, "缺少 root")
    return understand.start(
        root, model=str(body.get("model") or vision.VISION_MODEL),
        asr_model=str(body.get("asrModel") or "small"),
        do_vision=bool(body.get("doVision", True)),
        do_asr=bool(body.get("doAsr", True)),
        force_vision=bool(body.get("forceVision", False)),
        force_asr=bool(body.get("forceAsr", False)),
    )


@app.get("/api/understand/status")
def api_understand_status(jobId: str = ""):
    st = understand.status(jobId)
    if not st:
        raise HTTPException(404, "任务不存在")
    return st


@app.get("/api/understand/latest")
def api_understand_latest(root: str = ""):
    """最近一个 job（页面刷新后恢复进度/状态用）；无则 null。"""
    return understand.latest(root)


@app.post("/api/understand/stop")
def api_understand_stop(request: Request, body: dict = Body(...)):
    """请求优雅停止（当前素材完成后即止）。"""
    require_token(request)
    jid = str(body.get("jobId", "")).strip()
    if not jid:
        raise HTTPException(400, "缺少 jobId")
    result = understand.cancel(jid)
    if not result.get("ok"):
        raise HTTPException(409, result.get("error", "无法停止"))
    return result


@app.post("/api/understand/resume")
def api_understand_resume(request: Request, body: dict = Body(...)):
    """从断点续跑：复用旧 job 参数，已完成素材自动跳过。"""
    require_token(request)
    jid = str(body.get("jobId", "")).strip()
    if not jid:
        raise HTTPException(400, "缺少 jobId")
    result = understand.resume(jid)
    if not result.get("ok"):
        raise HTTPException(409, result.get("error", "无法续跑"))
    return result


@app.get("/api/content/search")
def api_content_search(q: str = "", root: str = "", limit: int = 100):
    """搜统一内容层（画面+可信对白），命中素材。"""
    if not q.strip():
        return {"query": q, "count": 0, "results": []}
    return search.search(q, root or None, limit)


@app.post("/api/content/build")
def api_content_build(request: Request, body: dict = Body(...)):
    """为单个素材重建统一内容层。支持 videoId 或 path（单文件转录后用）。"""
    require_token(request)
    vid = str(body.get("videoId", "")).strip()
    path = str(body.get("path", "")).strip()
    if not vid and path:
        from pathlib import Path as _Path
        norm = str(_Path(path).expanduser().resolve())
        with connect() as conn:
            row = conn.execute("SELECT video_id FROM videos WHERE abs_path=?", (norm,)).fetchone()
        vid = row["video_id"] if row else ""
    if not vid:
        raise HTTPException(400, "缺少 videoId 或 path")
    return understand.build_content(vid)
