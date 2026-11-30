"""对白可信度过滤：挡掉 Whisper 在无清晰人声素材上的幻觉文字。

典型幻觉（琼库什台实测）：
- 视频水印被当台词：「字幕by索兰娅」在多个不同视频重复出现
- 音乐/噪声被转成重复字：「我会把你带来的」重复十几遍、「阿阿阿阿…」
- 极短碎片：「slave」「嗯」

设计：纯逻辑函数，确定性可测；判定为低可信的对白不进统一内容层，
但仍保留在 segments 表（供检查），用 low_confidence 标记。
"""
from __future__ import annotations

import re
from collections import Counter


def _char_repeat_ratio(text: str) -> float:
    """最高频单字占比。'阿阿阿阿阿' → 1.0；正常句子 <0.3。"""
    chars = [c for c in text if not c.isspace()]
    if not chars:
        return 1.0
    return Counter(chars).most_common(1)[0][1] / len(chars)


def _max_phrase_repeat(text: str) -> int:
    """最长连续重复短语的重复次数。'我会带你来的'*12 → 12。"""
    s = re.sub(r"\s+", "", text)
    if not s:
        return 0
    best = 1
    # 枚举可能的短句（2-12 字），看整串是否由它重复构成
    for n in range(2, min(13, len(s) // 2 + 1)):
        unit = s[:n]
        if s == unit * (len(s) // n):
            best = max(best, len(s) // n)
        # 也检查连续 3 次以上重复（不要求整串）
        runs = re.findall(r"(?:" + re.escape(unit) + r"){3,}", s)
        if runs:
            best = max(best, max(len(r) // n for r in runs))
    return best


def is_low_confidence(text: str, cross_video_count: int = 0) -> tuple[bool, str]:
    """判断单条对白是否低可信。返回 (是否低可信, 原因)。

    cross_video_count: 该文本在多少个不同视频里出现（>1 多为水印/固定字幕）。
    """
    s = (text or "").strip()
    if not s:
        return True, "空文本"
    if len(s) <= 1:
        return True, "极短碎片"
    # 纯符号/数字
    if not any("\u4e00" <= c <= "\u9fff" or c.isalpha() for c in s):
        return True, "无有效字符"
    ratio = _char_repeat_ratio(s)
    if ratio >= 0.5 and len(s) >= 3:
        return True, f"单字重复率过高({ratio:.0%})"
    if _max_phrase_repeat(s) >= 3:
        return True, "短语连续重复"
    if cross_video_count >= 2 and len(s) <= 30:
        return True, f"跨视频重复({cross_video_count}个)"
    return False, ""


def filter_segments(segments: list[dict]) -> tuple[list[dict], list[dict]]:
    """批量过滤。返回 (可信列表, 低可信列表)，低可信的加 low_confidence 标记。

    先统计每条文本出现在几个不同 video，再逐条判定。
    """
    videos_by_text: dict[str, set[str]] = {}
    for s in segments:
        t = (s.get("text") or "").strip()
        if t:
            videos_by_text.setdefault(t, set()).add(s.get("video_id", ""))
    good, bad = [], []
    for s in segments:
        t = (s.get("text") or "").strip()
        low, reason = is_low_confidence(t, len(videos_by_text.get(t, ())))
        item = {**s, "low_confidence": low, "low_reason": reason}
        (bad if low else good).append(item)
    return good, bad
