"""FrameMind V0.3 端到端验证：真实 HTTP → 扫描 → 视觉分析 → 场景搜索 → 缩略图。

用法：先启动服务（FRAMEMIND_HOME=<库> .venv/bin/python run.py），
再运行：.venv/bin/python tests/e2e_v03.py <样本目录>
"""
from __future__ import annotations

import json
import re
import sys
import time
import urllib.parse
import urllib.request

BASE = "http://127.0.0.1:8790"
SAMPLES = sys.argv[1] if len(sys.argv) > 1 else "/tmp/fm-e2e-samples"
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
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read())


def main() -> int:
    tok = token()
    record("首页注入 token", bool(tok))

    # 1 扫描样本
    scanned = api("/api/scan", tok, {"root": SAMPLES, "writeJson": True})
    record("扫描样本", scanned["status"] == "done" and scanned["files_found"] >= 1,
           f"found={scanned['files_found']} new={scanned['files_new']}")

    vids = api("/api/videos", tok)["results"]
    record("入库视频", len(vids) >= 1, f"count={len(vids)}")
    if not vids:
        return 1
    vid = vids[0]["video_id"]

    # 2 启动分析（后台任务）
    queued = api(f"/api/video/{vid}/analyze", tok, {"force": True})
    record("分析任务入队", queued.get("queued") is True, str(queued))

    # 3 轮询直到完成
    st = {}
    for i in range(180):
        time.sleep(2)
        st = api(f"/api/video/{vid}/analyze/status", tok)
        if st.get("status") in ("done", "partial", "failed"):
            break
    record("分析任务完成", st.get("status") in ("done", "partial"),
           f"status={st.get('status')} segments={st.get('segment_count')} error={st.get('error')}")

    # 4 场景时间线
    scenes = api(f"/api/video/{vid}/scenes", tok)
    record("场景时间线有内容", len(scenes) >= 1,
           f"count={len(scenes)} 首段={scenes[0] if scenes else None}")
    if not scenes:
        return 1

    # 5 缩略图端点
    sid = scenes[0]["segment_id"]
    try:
        with urllib.request.urlopen(
            f"{BASE}/api/frame?video_id={vid}&segment_id={sid}", timeout=10
        ) as r:
            ctype = r.headers.get("Content-Type", "")
            size = len(r.read())
        record("缩略图返回图片", ctype.startswith("image/") and size > 100,
               f"type={ctype} bytes={size}")
    except Exception as e:  # noqa: BLE001
        record("缩略图返回图片", False, str(e))

    # 6 用真实客观描述里的词做场景搜索（验证 FTS/短词兜底 + 时间戳）
    q = next((s["objective"][:4] for s in scenes if len(s.get("objective") or "") >= 3), None)
    if not q:
        record("场景搜索命中", False, "客观描述太短，无法取词")
    else:
        hit = api(f"/api/scenes/search?q={urllib.parse.quote(q)}", tok)
        rec = hit["results"][0] if hit["results"] else {}
        ok = hit["count"] >= 1 and "start" in rec and rec.get("video_id") == vid
        record("场景搜索命中并带时间戳", ok,
               f"q={q} count={hit['count']} note={hit['note']} start={rec.get('start')}")

    failed = [r for r in RESULTS if not r[1]]
    print(f"\n总计 {len(RESULTS)} 条，通过 {len(RESULTS) - len(failed)}，失败 {len(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
