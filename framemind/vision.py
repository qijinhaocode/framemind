"""V0.3 视觉分析：场景切分 → 代表帧 → Qwen2.5VL 结构化理解。

设计原则：
- 不修改原视频；帧抽到缓存目录，可清理。
- 客观描述 / 情绪 / 剪辑建议分开存（用户明确要求三者不混）。
- 每个场景独立记录，支持增量、失败重试、换模型重跑。
"""
from __future__ import annotations

import base64
import json
import os
import re
import subprocess
from pathlib import Path

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")
VISION_MODEL = os.environ.get("FRAMEMIND_VISION_MODEL", "qwen2.5vl:7b")
CACHE_DIR = Path(os.environ.get("FRAMEMIND_FRAME_CACHE", Path.home() / ".framemind" / "frames"))

PROMPT = """你是一个纪录片素材管理员。请分析这一帧画面，用中文输出严格的 JSON（不要 markdown 围栏），格式：
{
  "objective": "客观描述：画面里实际出现了什么，不超过60字",
  "mood": ["情绪词1", "情绪词2"],
  "edit_hint": "剪辑建议：适合放在什么位置，不超过40字"
}
要求：客观描述只写画面真实可见内容，不要推测、不要华丽辞藻。mood 最多3个词。如果画面信息不足，客观描述写"画面信息不足"。""".strip()


def _run(cmd, timeout=120):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def detect_scenes(path: str, threshold: float = 0.3) -> list[float]:
    """用 ffmpeg scene detect 找镜头切换时间点（秒）。返回切点列表。"""
    p = _run([
        "ffmpeg", "-i", path,
        "-vf", f"select='gt(scene,{threshold})',metadata=print:file=-",
        "-an", "-f", "null", "-",
    ], timeout=300)
    times = []
    for line in (p.stderr or "").splitlines() + (p.stdout or "").splitlines():
        m = re.search(r"pts_time:([\d.]+)", line)
        if m:
            try:
                times.append(round(float(m.group(1)), 2))
            except ValueError:
                pass
    return sorted(set(times))


def build_segments(path: str, duration: float | None, threshold: float = 0.3,
                   long_shot_gap: float = 20.0) -> list[dict]:
    """把视频切成场景段：切点分段，长镜头再按 gap 二次切分。

    返回 [{start, end}]，末尾段 end 为视频时长（未知则 None）。
    大文件（>500MB）跳过耗时的全片 scene detect，改为按间隔均匀抽帧。
    """
    try:
        big = Path(path).stat().st_size > 500 * 1024 * 1024
    except OSError:
        big = False
    if big:
        # 均匀采样：每 30 秒一段，最多 20 段，避免大文件逐帧解码卡死
        total = duration or 600.0
        gap = max(30.0, total / 20)
        return [{"start": round(t, 2), "end": round(min(t + gap, total), 2)}
                for t in range(0, int(total), int(gap))][:20] or [{"start": 0.0, "end": None}]
    cuts = detect_scenes(path, threshold)
    bounds = [0.0] + cuts
    if duration:
        bounds.append(round(duration, 2))
    segments = []
    for i, start in enumerate(bounds[:-1]):
        end = bounds[i + 1]
        seg_len = end - start
        if duration and seg_len > long_shot_gap * 2:
            # 长镜头：内部按 gap 均匀补点，避免一个场景只抽一帧漏内容
            n = int(seg_len // long_shot_gap)
            for k in range(n):
                s = round(start + k * long_shot_gap, 2)
                e = round(start + (k + 1) * long_shot_gap, 2)
                segments.append({"start": s, "end": min(e, end)})
            if segments and segments[-1]["end"] < end:
                segments.append({"start": segments[-1]["end"], "end": end})
        else:
            segments.append({"start": start, "end": end if duration else None})
    return segments


def extract_frame(path: str, at: float, out_dir: Path, video_id: str, idx: int,
                  width: int = 512) -> str | None:
    """抽取指定时间点的代表帧（取该点后 0.1s 避免关键帧边界黑帧）。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{video_id}_{idx:03d}_{int(at * 100)}.jpg"
    if out.exists():
        return str(out)
    t = max(0, at + 0.1)
    p = _run([
        "ffmpeg", "-y", "-v", "error", "-ss", str(t), "-i", path,
        "-frames:v", "1", "-vf", f"scale={width}:-2", "-q:v", "3", str(out),
    ], timeout=60)
    return str(out) if p.returncode == 0 and out.exists() else None


def describe_frame(image_path: str, model: str = VISION_MODEL, timeout: int = 180) -> dict:
    """调用 Ollama 视觉模型，返回结构化 {objective, mood, edit_hint}。"""
    b64 = base64.b64encode(Path(image_path).read_bytes()).decode()
    payload = json.dumps({
        "model": model,
        "prompt": PROMPT,
        "images": [b64],
        "stream": False,
        "format": "json",
        "options": {"temperature": 0},
    })
    # 大图 base64 可达十几 MB，塞进 curl 命令行会超 ARG_MAX（Errno 7）
    # → 写临时文件，用 curl -d @file
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
        f.write(payload)
        payload_file = f.name
    try:
        p = subprocess.run(
            ["curl", "-s", "--max-time", str(timeout), f"{OLLAMA_URL}/api/generate",
             "-d", f"@{payload_file}"],
            capture_output=True, text=True, timeout=timeout + 10,
        )
    finally:
        try:
            Path(payload_file).unlink(missing_ok=True)
        except OSError:
            pass
    if p.returncode != 0:
        return {"error": f"curl 失败: {p.stderr[:200]}"}
    try:
        data = json.loads(p.stdout)
        raw = data.get("response", "").strip()
        raw = re.sub(r"^```(json)?|```$", "", raw, flags=re.MULTILINE).strip()
        parsed = json.loads(raw)
        return {
            "objective": str(parsed.get("objective", ""))[:200],
            "mood": [str(x) for x in parsed.get("mood", [])][:3] if isinstance(parsed.get("mood"), list) else [],
            "edit_hint": str(parsed.get("edit_hint", ""))[:120],
            "model": model,
        }
    except (json.JSONDecodeError, KeyError, TypeError) as e:
        return {"error": f"解析失败: {e}", "raw": (data.get('response', '') if 'data' in dir() else '')[:300]}


def prepare_image(path: str) -> str | None:
    """把图片转成 Ollama 可读的 JPEG（HEIC/RAW 用 sips 转），返回临时路径。

    返回的临时文件由调用方负责删除。
    """
    p = Path(path)
    ext = p.suffix.lower()
    if ext in {".jpg", ".jpeg", ".png", ".webp", ".bmp"}:
        return path  # Ollama 原生支持
    if ext in {".heic", ".heif", ".tif", ".tiff", ".dng", ".cr2", ".cr3", ".nef", ".arw"}:
        out = CACHE_DIR / f"_img_{p.stem}.jpg"
        out.parent.mkdir(parents=True, exist_ok=True)
        r = subprocess.run(["sips", "-s", "format", "jpeg", "-s", "formatOptions", "85",
                            str(p), "--out", str(out)], capture_output=True, text=True, timeout=120)
        if r.returncode == 0 and out.exists():
            return str(out)
    return None


def analyze_image(video_id: str, path: str, progress=None, model: str = VISION_MODEL) -> dict:
    """图片理解：转格式 → Ollama 视觉描述。返回单段场景列表（与视频同结构）。"""
    prepared = prepare_image(path)
    if not prepared:
        return {"video_id": video_id, "model": model,
                "segments": [{"error": "图片格式无法转换（需 sips 支持）", "start": 0, "end": None}]}
    try:
        desc = describe_frame(prepared, model=model)
        seg = {**desc, "start": 0.0, "end": None, "frame": prepared if prepared != path else None}
        if progress:
            progress(1, 1, seg)
        return {"video_id": video_id, "model": model, "segments": [seg]}
    finally:
        # sips 转出的临时 JPEG 用完即删；原图绝不动
        if prepared != path:
            try:
                Path(prepared).unlink(missing_ok=True)
            except OSError:
                pass


def analyze_video(video_id: str, path: str, duration: float | None,
                  progress=None, model: str = VISION_MODEL) -> dict:
    """完整视觉分析：切场景 → 抽帧 → VL 描述。返回场景列表。"""
    segments = build_segments(path, duration)
    results = []
    total = len(segments)
    for i, seg in enumerate(segments):
        frame = extract_frame(path, seg["start"], CACHE_DIR, video_id, i)
        if not frame:
            results.append({**seg, "error": "抽帧失败"})
            continue
        desc = describe_frame(frame, model=model)
        results.append({**seg, **desc, "frame": frame, "start": seg["start"], "end": seg.get("end")})
        if progress:
            progress(i + 1, total, seg)
    return {"video_id": video_id, "model": model, "segments": results}
