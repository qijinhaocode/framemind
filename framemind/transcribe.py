#!/usr/bin/env python3
"""视频 → 文字稿：给一个视频路径，输出带时间戳的文字稿 + SRT。

用法：
    python transcribe.py <视频路径> [选项]

选项：
    --model small         whisper 模型（tiny/base/small/medium/large-v3，默认 small）
    --lang zh             语言（默认 zh；不确定可传 auto）
    --out-dir DIR         文字稿输出目录（默认写在视频同目录）
    --sidecar-only        只写文件，不在终端打印文字稿
    --no-sidecar          只打印，不写文件
    --force               已存在文字稿时仍重新转录

流程：ffmpeg 抽出音频到临时文件 → mlx-whisper 转录 → 输出 {时间戳 文本} + SRT。
不修改原视频；临时音频用完即删。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# whisper 在 bilibili 项目的 venv 里（mlx-whisper 0.4.3，Apple Silicon 加速）
WHISPER_PY = Path(os.environ.get(
    "FRAMEMIND_WHISPER_PY",
    Path.home() / "maxapp" / "bilibili-batch-download" / ".venv" / "bin" / "python",
))
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".flv", ".m4v", ".ts", ".wmv", ".mp3", ".wav", ".m4a"}


def srt_time(sec: float) -> str:
    total_ms = round(sec * 1000)  # 避免浮点误差（65.234*1000=65233.999）
    h, rem = divmod(total_ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def check_env() -> str:
    """返回 ffmpeg 路径；缺依赖直接报错。"""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("找不到 ffmpeg。请先 brew install ffmpeg")
    if not WHISPER_PY.exists():
        raise RuntimeError(f"找不到 whisper 环境 {WHISPER_PY}。可设 FRAMEMIND_WHISPER_PY 指向带 mlx-whisper 的 python")
    # 确认 whisper 可用
    p = subprocess.run(
        [str(WHISPER_PY), "-c", "import mlx_whisper"],
        capture_output=True, text=True, timeout=30,
    )
    if p.returncode != 0:
        raise RuntimeError(f"whisper 环境不可用：{p.stderr.strip()[:200]}")
    return ffmpeg


def extract_audio(video: Path, ffmpeg: str, tmpdir: Path) -> Path:
    """从视频抽 16k 单声道 mp3；已是音频则直接返回原路径。"""
    if video.suffix.lower() in {".mp3", ".wav", ".m4a", ".flac", ".aac"}:
        return video
    out = tmpdir / "audio.mp3"
    p = subprocess.run(
        [ffmpeg, "-y", "-v", "error", "-i", str(video),
         "-vn", "-ac", "1", "-ar", "16000", "-codec:a", "libmp3lame", "-q:a", "4", str(out)],
        capture_output=True, text=True, timeout=600,
    )
    if p.returncode != 0 or not out.exists():
        raise RuntimeError(
            f"无法从视频提取音频——该视频可能没有音轨（如 DJI 只录画面的素材），"
            f"或 ffmpeg 不支持该格式。\n原始错误：{p.stderr.strip()[:240]}"
        )
    if out.stat().st_size < 1000:
        raise RuntimeError("导出的音频过小，视频可能没有音轨")
    return out


def transcribe(audio: Path, model: str, lang: str, progress=None) -> dict:
    """调用 mlx-whisper，返回 {text, segments}。progress(pct, msg) 报真实进度。

    mlx-whisper 没有进度回调，但传 verbose=False 会让内部 tqdm 把转录进度
    `N/总帧数 [.., Xframes/s]` 写到 stderr。这里逐行解析该行映射到 30~100%。

    注意：stderr 里还有一种 `Fetching 4 files: 4/4 [..it/s]` 是模型文件下载，
    不是转录进度，必须排除（否则会误报成"转录 4/4 帧"）。
    """
    import re

    worker = """
import sys, json, mlx_whisper
audio, model, lang = sys.argv[1], sys.argv[2], sys.argv[3]
kw = {"path_or_hf_repo": f"mlx-community/whisper-{model}-mlx", "verbose": False}
if lang and lang != "auto":
    kw["language"] = lang
r = mlx_whisper.transcribe(audio, **kw)
out = {"text": r.get("text", ""), "segments": [
    {"start": float(s["start"]), "end": float(s["end"]), "text": s["text"].strip()}
    for s in r.get("segments", [])
]}
json.dump(out, sys.stdout, ensure_ascii=False)
"""
    proc = subprocess.Popen(
        [str(WHISPER_PY), "-c", worker, str(audio), model, lang],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1,
    )
    stderr_chunks: list[str] = []
    # 只认 tqdm 的帧进度行：2980/3000 [00:01<.., 1819frames/s]
    # 排除 Fetching N files 那种 it/s 下载进度（模型文件校验/下载，非转录）
    frame_re = re.compile(r"(\d+)/(\d+)\s*\[[^\]]*frames?/s")  # noqa: W605
    fetch_re = re.compile(r"Fetching\s+\d+\s+files", re.I)
    last_pct = -1
    assert proc.stderr is not None
    for line in proc.stderr:
        stderr_chunks.append(line)
        # Fetching 4 files 每次都会打印（本地校验缓存也是它），不代表真下载，忽略
        if fetch_re.search(line):
            continue
        m = frame_re.search(line)
        if m and progress:
            cur, total = int(m.group(1)), int(m.group(2))
            if total > 0:
                # 转录占 30%~100%（前 30% 留给抽音频）
                pct = 30 + int(cur / total * 70)
                if pct > last_pct:
                    last_pct = pct
                    progress(pct, f"转录中 {pct}%")
    stdout, _ = proc.communicate(timeout=3600)
    if proc.returncode != 0:
        raise RuntimeError(f"Whisper 转录失败：{''.join(stderr_chunks)[-400:]}")
    try:
        return json.loads(stdout)
    except json.JSONDecodeError:
        raise RuntimeError(f"无法解析转录结果：{stdout[:300]}")


def render_text(result: dict) -> str:
    """人类可读的文字稿：时间戳 + 每句文本。"""
    lines = [f"# 文字稿（{len(result['segments'])} 段）", ""]
    for s in result["segments"]:
        lines.append(f"[{srt_time(s['start'])} --> {srt_time(s['end'])}]  {s['text']}")
    return "\n".join(lines)


def render_srt(result: dict) -> str:
    blocks = []
    for i, s in enumerate(result["segments"], 1):
        blocks.append(f"{i}\n{srt_time(s['start'])} --> {srt_time(s['end'])}\n{s['text']}\n")
    return "\n".join(blocks)


def transcribe_file(video_path, model="small", lang="zh", out_dir=None, force=False,
                    write_sidecar=True, progress=None) -> dict:
    """核心函数：视频路径 → 结构化结果。CLI 与网页 API 共用。

    返回 {ok, video, txt_path, srt_path, text, srt, segments, cached}。
    progress(pct, msg) 可选回调，pct 为 0-100 真实进度，用于网页端进度条。
    """
    video = Path(video_path).expanduser().resolve()
    if not video.exists():
        raise RuntimeError(f"文件不存在：{video}")
    if video.suffix.lower() not in VIDEO_EXT:
        raise RuntimeError(f"不支持的文件类型 {video.suffix}。支持：{', '.join(sorted(VIDEO_EXT))}")

    out_dir = Path(out_dir).expanduser().resolve() if out_dir else video.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    base = out_dir / video.stem
    txt_path, srt_path = base.with_suffix(".txt"), base.with_suffix(".srt")
    meta_path = base.with_suffix(".asr.json")

    # 缓存必须匹配模型+语言：换模型要重转（否则截图里选 medium 却读到 small 的旧稿）
    cached_meta = None
    if meta_path.exists():
        try:
            cached_meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            cached_meta = None
    cache_ok = (
        not force and txt_path.exists() and srt_path.exists()
        and cached_meta is not None
        and cached_meta.get("model") == model
        and cached_meta.get("lang") == lang
    )
    if cache_ok:
        return {
            "ok": True, "video": str(video), "cached": True,
            "model": model, "lang": lang,
            "txt_path": str(txt_path), "srt_path": str(srt_path),
            "text": txt_path.read_text(encoding="utf-8"),
            "srt": srt_path.read_text(encoding="utf-8"),
            "segments": [],
        }

    def emit(pct: int, message: str) -> None:
        if progress:
            progress(pct, message)

    ffmpeg = check_env()
    emit(2, "正在提取音频…")
    with tempfile.TemporaryDirectory(prefix="framemind-asr-") as td:
        audio = extract_audio(video, ffmpeg, Path(td))
        emit(30, f"音频就绪（{audio.stat().st_size // 1024} KB），开始转录…")
        result = transcribe(audio, model, lang, progress=emit)

    text, srt = render_text(result), render_srt(result)
    if write_sidecar:
        txt_path.write_text(text, encoding="utf-8")
        srt_path.write_text(srt, encoding="utf-8")
        meta_path.write_text(
            json.dumps({"model": model, "lang": lang, "segments": len(result["segments"])},
                       ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    emit(100, "完成")
    return {
        "ok": True, "video": str(video), "cached": False,
        "model": model, "lang": lang,
        "txt_path": str(txt_path), "srt_path": str(srt_path),
        "text": text, "srt": srt, "segments": result["segments"],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="视频 → 带时间戳文字稿 + SRT")
    ap.add_argument("video", help="视频/音频文件路径")
    ap.add_argument("--model", default="small", help="whisper 模型（默认 small）")
    ap.add_argument("--lang", default="zh", help="语言 zh/en/auto（默认 zh）")
    ap.add_argument("--out-dir", help="文字稿输出目录（默认视频同目录）")
    ap.add_argument("--sidecar-only", action="store_true", help="只写文件不打印")
    ap.add_argument("--no-sidecar", action="store_true", help="只打印不写文件")
    ap.add_argument("--force", action="store_true", help="已有文字稿时仍重新转录")
    args = ap.parse_args()

    try:
        r = transcribe_file(
            args.video, model=args.model, lang=args.lang, out_dir=args.out_dir,
            force=args.force, write_sidecar=not args.no_sidecar,
            progress=lambda pct, msg: print(f"[{pct:3d}%] {msg}", file=sys.stderr),
        )
    except RuntimeError as e:
        print(f"错误：{e}", file=sys.stderr)
        return 1

    if r["cached"]:
        print(f"已存在文字稿，跳过（加 --force 重新转录）：\n  {r['txt_path']}\n  {r['srt_path']}")
        return 0
    if not args.no_sidecar:
        print(f"已写入：\n  {r['txt_path']}\n  {r['srt_path']}", file=sys.stderr)
    if not args.sidecar_only:
        print(r["text"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
