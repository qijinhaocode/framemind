from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
from datetime import datetime
from pathlib import Path

from .db import connect

BAD_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
SUMMARY_MODEL = os.environ.get("FRAMEMIND_SUMMARY_MODEL", "deepseek-r1:latest")
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")

SUMMARY_PROMPT = """你是纪录片素材管理员。根据一段视频的画面描述和对话内容，为它起一个中文文件名摘要。
输出严格的 JSON（不要 markdown 围栏），格式：
{{"location": "拍摄地点，2-6字，无法判断填'未标注'", "summary": "这段视频在拍什么，6-12字，要具体"}}
要求：summary 用动词开头更好（如'戈壁驾车行驶'、'欣姐聊童年往事'），不要用'视频'、'素材'这类空词。
画面描述：{vision}
对话内容：{dialogue}
"""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def sanitize(text: str) -> str:
    s = BAD_CHARS.sub("", str(text or "")).strip()
    s = re.sub(r"\s+", "_", s)
    return s.strip("._-")[:24]


def _collect_context(conn: sqlite3.Connection, video_id: str) -> tuple[str, str]:
    """取摘要输入：优先用统一内容层（已过滤幻觉），没有则退回原始画面+对白。"""
    row = conn.execute("SELECT content_text FROM videos WHERE video_id=?", (video_id,)).fetchone()
    if row and row["content_text"]:
        # 统一内容层已是「画面描述。对话：…」结构，整体作为画面上下文喂给模型
        return row["content_text"][:600], ""
    vision_rows = conn.execute(
        "SELECT objective FROM segments WHERE video_id=? AND kind='vision' "
        "AND objective IS NOT NULL AND objective != '' LIMIT 6", (video_id,)
    ).fetchall()
    asr_rows = conn.execute(
        "SELECT text FROM segments WHERE video_id=? AND kind='asr' "
        "AND text IS NOT NULL AND text != '' ORDER BY start LIMIT 12", (video_id,)
    ).fetchall()
    vision = "；".join(dict(r)["objective"] for r in vision_rows)[:400]
    dialogue = "；".join(dict(r)["text"] for r in asr_rows)[:400]
    return vision, dialogue


def ai_summary(video_id: str, timeout: int = 60) -> dict:
    """用本地 Ollama 从画面+对话生成 {location, summary}。失败返回 ok=False。"""
    with connect() as conn:
        vision, dialogue = _collect_context(conn, video_id)
    if not vision and not dialogue:
        return {"ok": False, "reason": "该视频尚无画面描述或对白，先分析画面或转录"}
    prompt = SUMMARY_PROMPT.format(vision=vision or "无", dialogue=dialogue or "无")
    payload = json.dumps({
        "model": SUMMARY_MODEL, "prompt": prompt, "stream": False,
        "format": "json", "options": {"temperature": 0},
    })
    try:
        p = subprocess.run(
            ["curl", "-s", "--max-time", str(timeout), f"{OLLAMA_URL}/api/generate", "-d", payload],
            capture_output=True, text=True, timeout=timeout + 10,
        )
        if p.returncode != 0:
            return {"ok": False, "reason": f"Ollama 调用失败: {p.stderr[:120]}"}
        raw = json.loads(p.stdout).get("response", "").strip()
        raw = re.sub(r"^```(json)?|```$", "", raw, flags=re.MULTILINE).strip()
        data = json.loads(raw)
        return {
            "ok": True,
            "location": sanitize(data.get("location", "")),
            "summary": sanitize(data.get("summary", "")),
            "model": SUMMARY_MODEL,
        }
    except (json.JSONDecodeError, KeyError, TypeError, subprocess.TimeoutExpired) as e:
        return {"ok": False, "reason": f"摘要解析失败: {type(e).__name__}: {e}"}


def parse_hint(notes: str, tags: str, original_name: str) -> tuple[str, str]:
    """从人工备注/标签推断『地点』与『内容摘要』。V0.1 行为保留作兜底。"""
    parts = [p.strip() for p in (notes or "").split("|") if p.strip()]
    location, summary = "", ""
    if len(parts) >= 2:
        location, summary = parts[0], "|".join(parts[1:])
    elif parts:
        summary = parts[0]

    tag_list = [t.strip() for t in (tags or "").split(",") if t.strip()]
    if not location and tag_list:
        location = tag_list[0]
    if not summary:
        stem = Path(original_name).stem
        stem = re.sub(r"^(VID|IMG|DSC)[_-]?", "", stem, flags=re.IGNORECASE)
        stem = re.sub(r"^\d{8}[_-]?\d{0,6}[_-]?", "", stem)
        summary = stem.strip("_- ") or "内容"

    return sanitize(location) or "未知地点", sanitize(summary) or "内容"


def build_plan_rows(conn: sqlite3.Connection, root: str, use_ai: bool = False) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM videos WHERE root_path=? ORDER BY recorded_at, abs_path", (root,)
    ).fetchall()
    plans = []
    for i, row in enumerate(rows, start=1):
        manual = bool((row["manual_notes"] or "").strip())
        location, summary, source, name_note = None, None, "manual", ""
        if manual:
            location, summary = parse_hint(row["manual_notes"], row["manual_tags"], row["original_name"])
        elif use_ai:
            ai = ai_summary(row["video_id"])
            if ai.get("ok"):
                location, summary, source = ai["location"] or "未标注", ai["summary"] or "内容", "ai"
            else:
                # 降级不用错误信息当文件名，保持可读；原因只在 name_note 里提示
                location, summary, source = "未标注", "内容", "fallback"
                name_note = ai.get("reason", "")
        if not location or not summary:
            location, summary = parse_hint(row["manual_notes"], row["manual_tags"], row["original_name"])
            source = "fallback" if not manual else source
        date = (row["recorded_at"] or "")[:10].replace("-", "") or "未知日期"
        ext = Path(row["abs_path"]).suffix
        name = f"{date}_{i:03d}_{sanitize(location)}_{sanitize(summary)}{ext}"
        plans.append({
            "video_id": row["video_id"],
            "old_path": row["abs_path"],
            "new_path": str(Path(row["abs_path"]).with_name(name)),
            "new_name": name,
            "current_name": row["current_name"],
            "recorded_at": row["recorded_at"],
            "time_source": row["time_source"],
            "name_source": source,
            "name_note": name_note,
        })
    return plans


def preview(root: str, use_ai: bool = False) -> dict:
    """只生成建议，不写任何文件、不改原视频。"""
    root = str(Path(root).expanduser().resolve())
    with connect() as conn:
        conn.execute("DELETE FROM rename_plans WHERE status='preview'")
        plans = build_plan_rows(conn, root, use_ai=use_ai)
        for p in plans:
            cur = conn.execute(
                "INSERT INTO rename_plans(video_id, old_path, new_path, status, created_at) "
                "VALUES (?,?,?,'preview',?)",
                (p["video_id"], p["old_path"], p["new_path"], _now()),
            )
            p["plan_id"] = cur.lastrowid
        conn.commit()
    return {"root": root, "count": len(plans), "plans": plans,
            "ai_used": use_ai, "model": SUMMARY_MODEL if use_ai else None}


def _rename_pair(old: str, new: str) -> None:
    os.rename(old, new)
    old_side, new_side = old + ".json", new + ".json"
    if os.path.exists(old_side):
        if os.path.exists(new_side):
            raise FileExistsError(f"旁路文件目标已存在: {new_side}")
        os.rename(old_side, new_side)


def apply(plan_ids: list[int]) -> dict:
    applied, failed = [], []
    with connect() as conn:
        done: list[sqlite3.Row] = []
        try:
            for pid in plan_ids:
                plan = conn.execute(
                    "SELECT * FROM rename_plans WHERE plan_id=? AND status='preview'", (pid,)
                ).fetchone()
                if not plan:
                    failed.append({"plan_id": pid, "error": "计划不存在或已处理"})
                    continue
                if not os.path.exists(plan["old_path"]):
                    failed.append({"plan_id": pid, "error": f"源文件不存在: {plan['old_path']}"})
                    continue
                if os.path.exists(plan["new_path"]):
                    failed.append({"plan_id": pid, "error": f"目标已存在: {plan['new_path']}"})
                    continue
                _rename_pair(plan["old_path"], plan["new_path"])
                done.append(plan)
            for plan in done:
                conn.execute(
                    "UPDATE videos SET current_name=?, abs_path=?, updated_at=? WHERE video_id=?",
                    (Path(plan["new_path"]).name, plan["new_path"], _now(), plan["video_id"]),
                )
                conn.execute(
                    "UPDATE rename_plans SET status='applied', applied_at=? WHERE plan_id=?",
                    (_now(), plan["plan_id"]),
                )
                applied.append(plan["plan_id"])
            conn.commit()
        except Exception as e:  # noqa: BLE001
            conn.rollback()
            for plan in reversed(done):
                if os.path.exists(plan["new_path"]):
                    _rename_pair(plan["new_path"], plan["old_path"])
            failed.append({"plan_id": None, "error": f"{type(e).__name__}: {e}"})
    return {"applied": applied, "failed": failed}


def undo(plan_id: int) -> dict:
    with connect() as conn:
        plan = conn.execute(
            "SELECT * FROM rename_plans WHERE plan_id=? AND status='applied'", (plan_id,)
        ).fetchone()
        if not plan:
            return {"ok": False, "error": "计划不存在或未执行"}
        if not os.path.exists(plan["new_path"]):
            return {"ok": False, "error": f"当前文件不存在: {plan['new_path']}"}
        if os.path.exists(plan["old_path"]):
            return {"ok": False, "error": f"原路径已被占用: {plan['old_path']}"}
        try:
            _rename_pair(plan["new_path"], plan["old_path"])
        except OSError as e:
            return {"ok": False, "error": str(e)}
        conn.execute(
            "UPDATE videos SET current_name=?, abs_path=?, updated_at=? WHERE video_id=?",
            (Path(plan["old_path"]).name, plan["old_path"], _now(), plan["video_id"]),
        )
        conn.execute("UPDATE rename_plans SET status='undone' WHERE plan_id=?", (plan_id,))
        conn.commit()
    return {"ok": True, "restored": plan["old_path"]}


def history(limit: int = 50) -> list[dict]:
    with connect() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM rename_plans ORDER BY plan_id DESC LIMIT ?", (limit,)
        )]
