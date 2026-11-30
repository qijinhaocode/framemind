from __future__ import annotations

import platform
import subprocess


def pick_file() -> dict:
    """调用系统原生文件选择器，选单个视频文件。返回 {ok, path/error/cancelled}。"""
    system = platform.system()
    if system == "Darwin":
        script = (
            'POSIX path of (choose file with prompt "选择要转录的视频/音频文件" '
            'of type {"public.movie", "public.audio"})'
        )
        try:
            p = subprocess.run(
                ["osascript", "-e", script],
                capture_output=True, text=True, timeout=300,
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            return {"ok": False, "error": f"无法打开文件选择器: {e}"}
        if p.returncode != 0:
            text = (p.stderr or p.stdout or "").lower()
            if "cancel" in text or "-128" in text:
                return {"ok": False, "cancelled": True}
            return {"ok": False, "error": (p.stderr or p.stdout or "未知错误").strip()}
        path = (p.stdout or "").strip()
        return {"ok": True, "path": path} if path else {"ok": False, "cancelled": True}
    return {
        "ok": False,
        "error": f"{system} 暂不支持原生文件选择器，请直接粘贴文件路径。",
    }


def pick_folder() -> dict:
    """调用系统原生文件夹选择器。返回 {ok, path/error/cancelled}。"""
    system = platform.system()
    if system == "Darwin":
        script = 'POSIX path of (choose folder with prompt "选择素材文件夹")'
        try:
            p = subprocess.run(
                ["osascript", "-e", script],
                capture_output=True, text=True, timeout=300,
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            return {"ok": False, "error": f"无法打开文件夹选择器: {e}"}
        if p.returncode != 0:
            text = (p.stderr or p.stdout or "").lower()
            if "cancel" in text or "-128" in text:
                return {"ok": False, "cancelled": True}
            return {"ok": False, "error": (p.stderr or p.stdout or "未知错误").strip()}
        path = (p.stdout or "").strip()
        return {"ok": True, "path": path} if path else {"ok": False, "cancelled": True}
    return {
        "ok": False,
        "error": f"{system} 暂不支持原生选择器，请直接在输入框粘贴文件夹绝对路径。",
    }
