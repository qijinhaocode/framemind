"""V0.4 真实端到端：扫描 → 批量转录 → 对话时间线 → AI 重命名摘要。

需服务在 8790 运行（用测试库）。素材目录由命令行参数给出。
用法：.venv/bin/python tests/e2e_v04.py /tmp/fm-v04-e2e
"""
from __future__ import annotations

import json
import re
import sys
import time
import urllib.parse
import urllib.request

BASE = "http://127.0.0.1:8790"
ROOT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/fm-v04-e2e"
RESULTS = []


def record(name, ok, detail=""):
    RESULTS.append((name, ok))
    print(f"{'PASS' if ok else 'FAIL'} | {name}" + (f" | {detail}" if detail else ""), flush=True)


def token():
    html = urllib.request.urlopen(BASE + "/", timeout=5).read().decode()
    m = re.search(r'framemind-token" content="([^"]+)"', html)
    return m.group(1) if m else ""


def api(path, tok, body=None, timeout=120):
    headers = {"x-framemind-token": tok}
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode()
    req = urllib.request.Request(BASE + path, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def main():
    tok = token()
    record("token 注入", bool(tok))

    # 1) 扫描
    scan = api("/api/scan", tok, {"root": ROOT, "writeJson": True})
    record("扫描素材", scan.get("status") == "done" and scan.get("files_found", 0) >= 3,
           f"found={scan.get('files_found')} new={scan.get('files_new')}")

    # 2) 批量转录预览
    prev = api("/api/batch/preview?root=" + urllib.parse.quote(ROOT) + "&model=small&lang=zh", tok)
    # 首次运行 todo==总数；重跑时已转录的会被跳过（增量），todo 可能为 0
    record("批量预览列出待转录", prev.get("total", 0) >= 3
           and prev.get("todo", 0) + prev.get("skipped", 0) == prev.get("total", 0),
           f"total={prev.get('total')} todo={prev.get('todo')} skipped={prev.get('skipped')}")

    # 3) 启动批量转录
    r = api("/api/batch/start", tok, {"root": ROOT, "model": "small", "lang": "zh"})
    jid = r.get("jobId", "")
    record("批量任务提交", bool(jid), f"jobId={jid}")

    st = {}
    for _ in range(180):
        time.sleep(1)
        st = api("/api/batch/status?jobId=" + urllib.parse.quote(jid), tok)
        if st.get("status") == "done":
            break
    record("批量转录完成且无失败", st.get("status") == "done" and not st.get("failed"),
           f"status={st.get('status')} done={st.get('done')} failed={len(st.get('failed') or [])}"
           + (f" err={(st.get('failed') or [{}])[0].get('error','')}" if st.get("failed") else ""))

    # 4) 时间线统计
    stats = api("/api/timeline/stats?root=" + urllib.parse.quote(ROOT), tok)
    record("时间线统计有对白", stats.get("videos_with_dialogue", 0) >= 2
           and stats.get("dialogue_segments", 0) >= 2,
           f"videos={stats.get('videos_with_dialogue')} segs={stats.get('dialogue_segments')}")

    # 5) 全库时间线
    tl = api("/api/timeline?root=" + urllib.parse.quote(ROOT), tok)
    record("全库时间线返回片段", tl.get("count", 0) >= 2, f"count={tl.get('count')}")

    # 6) 对话搜索（用真实转录内容里的词）
    segs = tl.get("results", [])
    sample = ""
    for s in segs:
        text = s.get("text", "")
        if len(text) >= 4:
            sample = text[:3]
            break
    if sample:
        sr = api("/api/timeline/search?q=" + urllib.parse.quote(sample)
                 + "&root=" + urllib.parse.quote(ROOT), tok)
        record("对话搜索命中", sr.get("count", 0) >= 1,
               f"q={sample} count={sr.get('count')} note={sr.get('note')}")
    else:
        record("对话搜索命中", False, "无足够长的对白可搜")

    # 7) AI 重命名摘要预览（真实调 Ollama）
    rp = api("/api/rename/preview", tok, {"root": ROOT, "useAi": True}, timeout=600)
    ai_count = sum(1 for p in rp.get("plans", []) if p.get("name_source") == "ai")
    record("AI 摘要预览生成", rp.get("count", 0) >= 3 and ai_count >= 1,
           f"plans={rp.get('count')} ai={ai_count}")
    sample_plan = next((p for p in rp.get("plans", []) if p.get("name_source") == "ai"), None)
    if sample_plan:
        record("AI 文件名可读", len(sample_plan.get("new_name", "")) > 12
               and "未知日期" not in sample_plan["new_name"],
               sample_plan.get("new_name", ""))

    failed = [n for n, ok in RESULTS if not ok]
    print(f"\n总计 {len(RESULTS)} 条，通过 {len(RESULTS)-len(failed)}，失败 {len(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
