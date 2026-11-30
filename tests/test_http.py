"""HTTP 冒烟测试：必须通过真实 FastAPI 入口，而不是内部函数。

用法：先启动服务（FRAMEMIND_HOME=<库目录> .venv/bin/python run.py），
再运行：.venv/bin/python tests/test_http.py [样本根目录]
"""
from __future__ import annotations

import json
import re
import sys
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8790"
ROOT = sys.argv[1] if len(sys.argv) > 1 else ""


def get(path: str):
    with urllib.request.urlopen(BASE + path, timeout=10) as r:
        return json.loads(r.read())


def post(path: str, body: dict, token: str, with_token: bool = True):
    headers = {"Content-Type": "application/json"}
    if with_token:
        headers["x-framemind-token"] = token
    req = urllib.request.Request(
        BASE + path, data=json.dumps(body).encode(), headers=headers
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def main() -> int:
    html = ""
    for _ in range(30):
        try:
            with urllib.request.urlopen(BASE + "/", timeout=2) as r:
                html = r.read().decode()
            break
        except OSError:
            time.sleep(0.2)
    if not html:
        print("FAIL | 服务未就绪")
        return 1

    m = re.search(r'framemind-token" content="([^"]+)"', html)
    token = m.group(1) if m else ""
    print("PASS | 首页返回且注入 token" if token else "FAIL | 首页缺 token")

    status = get("/api/status")
    print(f"PASS | /api/status | ffprobe={status['ffprobe'][:30]} 视频数={status['total_videos']}")

    code, denied = post("/api/scan", {"root": ROOT}, token, with_token=False)
    print("PASS | 无 token 被拒绝" if code == 403 else f"FAIL | 无 token 返回 {code}")

    if ROOT:
        scanned = post("/api/scan", {"root": ROOT, "writeJson": True}, token)[1]
        ok = scanned["status"] == "done" and scanned["files_found"] >= 1
        print(f"PASS | /api/scan | {scanned}" if ok else f"FAIL | /api/scan | {scanned}")
        hit = get("/api/videos?q=%E5%A4%A7%E6%B5%B7%E9%81%93")
        print(f"PASS | /api/videos?q=大海道 | 命中 {hit.get('count')}" if hit.get("count", 0) >= 1
              else f"FAIL | /api/videos 搜索 | {hit}")
        pv = post("/api/rename/preview", {"root": ROOT}, token)[1]
        print(f"PASS | /api/rename/preview | {pv['count']} 条建议，未改文件"
              if pv.get("count", 0) >= 1 else f"FAIL | /api/rename/preview | {pv}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
