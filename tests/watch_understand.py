"""只读监控：每 interval 秒打印一次自动理解 job 进度（不干扰任务）。

用法：.venv/bin/python tests/watch_understand.py <jobId> [interval=60] [max_times=60]
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request

JOB = sys.argv[1] if len(sys.argv) > 1 else ""
INTERVAL = int(sys.argv[2]) if len(sys.argv) > 2 else 60
MAX = int(sys.argv[3]) if len(sys.argv) > 3 else 60
URL = "http://127.0.0.1:8790/api/understand/status?jobId=" + JOB

for i in range(MAX):
    try:
        with urllib.request.urlopen(URL, timeout=10) as r:
            st = json.load(r)
        print(f"[{time.strftime('%H:%M:%S')}] {st['status']:11s} "
              f"{st['done']}/{st['total']} ({st['progress_pct']}%) "
              f"失败 {len(st.get('failed', []))} · {st['progress']}", flush=True)
        if st["status"] in ("done", "cancelled", "interrupted"):
            break
    except Exception as e:
        print(f"[{time.strftime('%H:%M:%S')}] 查询失败: {e}", flush=True)
    if i < MAX - 1:
        time.sleep(INTERVAL)
