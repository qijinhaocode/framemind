"""语音转录 HTTP API 端到端测试（需服务在 8790 运行）。

用法：.venv/bin/python tests/test_asr_api.py [视频路径]
"""
from __future__ import annotations

import json
import re
import sys
import time
import urllib.parse
import urllib.request

BASE = "http://127.0.0.1:8790"
VIDEO = sys.argv[1] if len(sys.argv) > 1 else "/Volumes/Lenovo PS9/赛里木湖/VID_20260425_170906_00_007.mp4"
RESULTS = []


def record(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'} | {name}" + (f" | {detail}" if detail else ""))


def token() -> str:
    with urllib.request.urlopen(BASE + "/", timeout=5) as r:
        html = r.read().decode()
    m = re.search(r'framemind-token" content="([^"]+)"', html)
    return m.group(1) if m else ""


def api(path: str, tok: str, body: dict | None = None):
    headers = {"x-framemind-token": tok}
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode()
    req = urllib.request.Request(BASE + path, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def main() -> int:
    tok = token()
    record("首页注入 token", bool(tok))

    # 启动转录
    r = api("/api/transcribe", tok, {
        "path": VIDEO, "model": "small", "lang": "zh",
        "outDir": "/tmp/fm-asr-api-test", "force": True,
    })
    jid = r.get("jobId", "")
    record("提交转录任务", bool(jid), f"jobId={jid}")

    # 轮询状态
    st = {}
    for _ in range(120):
        time.sleep(1)
        st = api("/api/transcribe/status?jobId=" + urllib.parse.quote(jid), tok)
        if st.get("status") in ("done", "failed"):
            break
    record("转录任务完成", st.get("status") == "done",
           f"status={st.get('status')} progress={st.get('progress')} error={st.get('error')}")

    # 拿结果
    res = api("/api/transcribe/result?jobId=" + urllib.parse.quote(jid), tok)
    text = res.get("text", "")
    segs = res.get("segments", [])
    record("文字稿有内容", len(text) > 20 and len(segs) >= 5,
           f"字数={len(text)} 片段数={len(segs)}")
    record("SRT 时间戳格式", "-->" in res.get("srt", "") and "00:00:" in res.get("srt", ""),
           f"srt 长度={len(res.get('srt',''))}")
    record("sidecar 路径返回", bool(res.get("txt_path")) and bool(res.get("srt_path")),
           f"txt={res.get('txt_path')}")

    failed = [x for x in RESULTS if not x[1]]
    print(f"\n总计 {len(RESULTS)} 条，通过 {len(RESULTS) - len(failed)}，失败 {len(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
