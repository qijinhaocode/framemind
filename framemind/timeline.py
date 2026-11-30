"""全库对话时间线：把所有视频的转录对白按时间串成一条线，可按内容搜索定位。

数据来源：segments 表中 kind='asr' 的行（由 batch.py 写入）。
与单视频的场景时间线（analyze.scene_timeline）不同，这里是跨素材的。
"""
from __future__ import annotations

import json
from pathlib import Path

from .db import connect
from .search import _terms


def _norm(root: str) -> str:
    """与 scanner 存库一致的路径规范化。"""
    return str(Path(root).expanduser().resolve()) if root else root


def stats(root: str | None = None) -> dict:
    """有多少视频有对白 / 多少对白片段。"""
    vwhere, vparams = [], []
    if root:
        vwhere.append("root_path = ?")
        vparams.append(_norm(root))
    vclause = (" WHERE " + " AND ".join(vwhere)) if vwhere else ""

    swhere = ["s.kind='asr'", "s.text IS NOT NULL", "s.text != ''"]
    sparams: list = []
    if root:
        swhere.append("v.root_path = ?")
        sparams.append(_norm(root))
    with connect() as conn:
        r = conn.execute(
            "SELECT COUNT(DISTINCT s.video_id) AS videos, COUNT(*) AS segments "
            "FROM segments s JOIN videos v ON v.video_id=s.video_id "
            "WHERE " + " AND ".join(swhere), sparams
        ).fetchone()
        total_videos = conn.execute(
            "SELECT COUNT(*) AS n FROM videos" + vclause, vparams
        ).fetchone()["n"]
    return {
        "videos_with_dialogue": r["videos"],
        "dialogue_segments": r["segments"],
        "total_videos": total_videos,
    }


def timeline(root: str | None = None, limit: int = 500, video_id: str | None = None) -> dict:
    """按素材拍摄时间 + 片段时间排序的对话时间线。"""
    where = ["s.kind='asr'", "s.text IS NOT NULL", "s.text != ''"]
    params: list = []
    if root:
        where.append("v.root_path = ?")
        params.append(_norm(root))
    if video_id:
        where.append("s.video_id = ?")
        params.append(video_id)
    sql = (
        "SELECT s.segment_id, s.video_id, s.start, s.end, s.text, s.model, s.lang, "
        "v.current_name, v.abs_path, v.recorded_at "
        "FROM segments s JOIN videos v ON v.video_id=s.video_id "
        "WHERE " + " AND ".join(where) +
        " ORDER BY v.recorded_at ASC, s.start ASC LIMIT ?"
    )
    params.append(limit)
    with connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    return {"count": len(rows), "results": [dict(r) for r in rows]}


def search_dialogue(query: str, root: str | None = None, video_id: str | None = None,
                    limit: int = 100) -> dict:
    """按对白内容搜索，返回命中的时间点（可定位到视频+秒数）。

    与 search()/search_scenes() 同策略：>=3 字符走 FTS5 trigram，短词 LIKE 兜底。
    """
    terms = _terms(query)
    if not terms:
        return {"query": query, "count": 0, "results": [], "note": "空查询"}

    fts_terms = [f'"{t}"' for t in terms if len(t) >= 3]
    like_terms = [t for t in terms if len(t) < 3]
    where = ["s.kind='asr'", "s.text IS NOT NULL"]
    params: list = []
    join_fts = False
    if fts_terms:
        join_fts = True
        where.append("dialogue_fts MATCH ?")
        params.append(" AND ".join(fts_terms))
    for term in like_terms:
        where.append("s.text LIKE ?")
        params.append(f"%{term}%")
    if root:
        where.append("v.root_path = ?")
        params.append(_norm(root))
    if video_id:
        where.append("s.video_id = ?")
        params.append(video_id)

    sql = (
        "SELECT s.segment_id, s.video_id, s.start, s.end, s.text, "
        "v.current_name, v.abs_path, v.recorded_at "
        "FROM segments s JOIN videos v ON v.video_id=s.video_id "
    )
    if join_fts:
        sql += " JOIN dialogue_fts ON dialogue_fts.rowid = s.segment_id "
    sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY v.recorded_at ASC, s.start ASC LIMIT ?"
    params.append(limit)
    with connect() as conn:
        try:
            rows = conn.execute(sql, params).fetchall()
            error = None
        except Exception as e:  # noqa: BLE001
            rows, error = [], f"{type(e).__name__}: {e}"
    return {
        "query": query, "count": len(rows),
        "results": [dict(r) for r in rows],
        "note": "短词走 LIKE 兜底" if like_terms else "FTS5 trigram",
        "error": error,
    }
