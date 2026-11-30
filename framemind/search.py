from __future__ import annotations

import json
import re

from .db import connect

COLUMNS = "current_name, abs_path, manual_notes, manual_tags"


def _terms(query: str) -> list[str]:
    raw = re.split(r"\s+AND\s+|\s+", query.strip(), flags=re.IGNORECASE)
    out = []
    for t in raw:
        t = t.strip().strip('"')
        if t and t.upper() not in ("AND", "OR"):
            out.append(t)
    return out


def search(query: str, root: str | None = None, limit: int = 100) -> dict:
    """关键词搜索。

    FTS5 trigram 对 <3 字符的中文词（如『欣姐』）无法命中 —— 这部分走 LIKE 兜底。
    因此短词很长词都能搜到，只是短词走的是扫描而非倒排索引。
    """
    terms = _terms(query)
    if not terms:
        return {"query": query, "count": 0, "results": [], "note": "空查询"}

    fts_terms = [f'"{t}"' for t in terms if len(t) >= 3]
    like_terms = [t for t in terms if len(t) < 3]

    sql = "SELECT v.* FROM videos v"
    params: list = []
    if fts_terms:
        sql += " JOIN videos_fts ON videos_fts.rowid = v.rowid"
        sql += " WHERE videos_fts MATCH ?"
        params.append(" AND ".join(fts_terms))
    for term in like_terms:
        sql += (" AND " if params else " WHERE ") + (
            "(v.current_name LIKE ? OR v.abs_path LIKE ? OR "
            "v.manual_notes LIKE ? OR v.manual_tags LIKE ? OR v.content_text LIKE ?)"
        )
        params.extend([f"%{term}%"] * 5)
    if root:
        sql += (" AND " if params else " WHERE ") + "v.root_path = ?"
        params.append(root)
    sql += " ORDER BY v.recorded_at DESC LIMIT ?"
    params.append(limit)

    with connect() as conn:
        try:
            rows = conn.execute(sql, params).fetchall()
            error = None
        except Exception as e:  # noqa: BLE001
            rows = []
            error = f"{type(e).__name__}: {e}"
    return {
        "query": query,
        "count": len(rows),
        "results": [dict(r) for r in rows],
        "note": ("短词走 LIKE 兜底" if like_terms else "FTS5 trigram"),
        "error": error,
    }


def search_scenes(query: str, video_id: str | None = None, root: str | None = None,
                  limit: int = 100) -> dict:
    """V0.3 场景级搜索：命中具体片段并返回时间点。

    与 search() 同策略：FTS5 trigram（>=3 字符）走倒排索引，
    <3 字符的短词（如『欣姐』『戈壁』）走 LIKE 兜底；混合词是 AND 关系。
    返回的是一条条『片段』而非整个视频，带 start/end/frame，可直接定位。
    """
    terms = _terms(query)
    if not terms:
        return {"query": query, "count": 0, "results": [], "note": "空查询"}

    fts_terms = [f'"{t}"' for t in terms if len(t) >= 3]
    like_terms = [t for t in terms if len(t) < 3]

    sql = (
        "SELECT s.segment_id, s.video_id, s.start, s.end, s.objective, s.mood, "
        "s.edit_hint, s.frame, v.current_name, v.abs_path, v.recorded_at "
        "FROM segments s JOIN videos v ON v.video_id = s.video_id"
    )
    params: list = []
    where = ["s.objective IS NOT NULL"]
    if fts_terms:
        sql += " JOIN segments_fts ON segments_fts.rowid = s.segment_id"
        where.append("segments_fts MATCH ?")
        params.append(" AND ".join(fts_terms))
    for term in like_terms:
        where.append(
            "(s.objective LIKE ? OR s.mood LIKE ? OR s.edit_hint LIKE ? "
            "OR v.current_name LIKE ?)"
        )
        params.extend([f"%{term}%"] * 4)
    if video_id:
        where.append("s.video_id = ?")
        params.append(video_id)
    if root:
        where.append("v.root_path = ?")
        params.append(root)
    sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY v.recorded_at DESC, s.start ASC LIMIT ?"
    params.append(limit)

    with connect() as conn:
        try:
            rows = conn.execute(sql, params).fetchall()
            error = None
        except Exception as e:  # noqa: BLE001
            rows = []
            error = f"{type(e).__name__}: {e}"

    results = []
    for r in rows:
        d = dict(r)
        try:
            d["mood"] = json.loads(d["mood"] or "[]")
        except json.JSONDecodeError:
            d["mood"] = []
        results.append(d)

    return {
        "query": query,
        "count": len(results),
        "results": results,
        "note": ("短词走 LIKE 兜底" if like_terms else "FTS5 trigram"),
        "error": error,
    }


def list_videos(root: str | None = None, limit: int = 200, offset: int = 0) -> dict:
    with connect() as conn:
        if root:
            rows = conn.execute(
                "SELECT * FROM videos WHERE root_path=? ORDER BY recorded_at DESC LIMIT ? OFFSET ?",
                (root, limit, offset),
            ).fetchall()
            total = conn.execute(
                "SELECT COUNT(*) AS n FROM videos WHERE root_path=?", (root,)
            ).fetchone()["n"]
        else:
            rows = conn.execute(
                "SELECT * FROM videos ORDER BY recorded_at DESC LIMIT ? OFFSET ?", (limit, offset)
            ).fetchall()
            total = conn.execute("SELECT COUNT(*) AS n FROM videos").fetchone()["n"]
    return {"total": total, "results": [dict(r) for r in rows]}


def get_video(video_id: str) -> dict | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM videos WHERE video_id=?", (video_id,)).fetchone()
    return dict(row) if row else None
