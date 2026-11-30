"""自动理解 job 级机制确定性测试：落库 / 取消 / 断点续跑 / 重启中断恢复。

不真跑 Ollama / Whisper：monkeypatch analyze + transcribe，用可控 sleep 模拟耗时。
运行：.venv/bin/python tests/test_understand_jobs.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

TMP = tempfile.mkdtemp(prefix="fm-jobs-")
os.environ["FRAMEMIND_HOME"] = TMP
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from framemind import understand  # noqa: E402
from framemind.db import connect, init_db  # noqa: E402

RESULTS = []
N = 8  # 素材数


def record(name, ok, detail=""):
    RESULTS.append((name, ok))
    print(f"{'PASS' if ok else 'FAIL'} | {name}" + (f" | {detail}" if detail else ""), flush=True)


def seed():
    init_db()
    with connect() as c:
        c.execute("INSERT INTO roots(root_path,volume_uuid) VALUES('/r','v')")
        for i in range(N):
            vid = f"v{i}"
            c.execute(
                "INSERT INTO videos(video_id,root_path,volume_uuid,abs_path,original_name,"
                "current_name,size_bytes,recorded_at,media_kind,has_audio,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (vid, "/r", "v", f"/r/c{i}.mp4", f"c{i}.mp4", f"c{i}.mp4", 1000,
                 f"2026-01-01T00:00:{i:02d}", "video", 0, "2026-01-01"),
            )
        c.commit()


# ---- 可控假 analyze：记录被处理的 vid，可 sleep ----
CALLS: list[str] = []
DELAY = 0.0


def fake_analyze(video_id, model, force=False, progress=None):
    CALLS.append(video_id)
    if DELAY:
        time.sleep(DELAY)
    if progress:
        progress(1, 1, {})  # vision 风格签名 progress(cur, total, seg)
    return {"ok": True}


understand.analyze.analyze = fake_analyze
understand.transcribe.transcribe_file = lambda *a, **k: {"segments": []}

seed()

# ---- 1. start 落库 + 字段完整 ----
r = understand.start("/r", model="fake-vl", do_asr=False)
jid = r["jobId"]
st = understand.status(jid)
record("start 落库且参数保存", bool(st and st["status"] in ("queued", "running")
                                and st["params"]["model"] == "fake-vl"),
       f"status={st and st['status']}")

# 等线程跑完（8 * DELAY=0 很快）
deadline = time.time() + 10
while time.time() < deadline:
    st = understand.status(jid)
    if st["status"] == "done":
        break
    time.sleep(0.02)
record("跑完状态 done 且进度 100", st["status"] == "done" and st["progress_pct"] == 100,
       f"{st['status']} {st['progress_pct']}% done={st['done']}")
record("全部素材被处理且无重复", len(CALLS) == N and len(set(CALLS)) == N, f"calls={len(CALLS)}")

# ---- 2. 中断：中途 cancel，优雅停止，已完成的保留 ----
CALLS.clear()
DELAY = 0.05
r2 = understand.start("/r", model="fake-vl", do_asr=False)
jid2 = r2["jobId"]
time.sleep(DELAY * 3)  # 跑约 3 个素材时请求停止
c = understand.cancel(jid2)
record("cancel 返回成功", c.get("ok") is True, str(c))
deadline = time.time() + 10
while time.time() < deadline:
    st2 = understand.status(jid2)
    if st2["status"] in ("cancelled", "done"):
        break
    time.sleep(0.02)
record("取消后状态 cancelled", st2["status"] == "cancelled", st2["status"])
record("取消时只处理部分素材（优雅停）", 0 < len(CALLS) < N, f"calls={len(CALLS)}/{N}")
record("取消时 done 与实际处理一致", st2["done"] == len(CALLS), f"done={st2['done']} calls={len(CALLS)}")

# ---- 3. 续跑：从断点继续，只处理剩余素材 ----
before = set(CALLS)
r3 = understand.resume(jid2)
record("resume 返回新 jobId（复用旧参数）", r3.get("ok") is True and r3["jobId"] != jid2, str(r3))
jid3 = r3["jobId"]
st3 = understand.status(jid3)
record("resume 继承旧参数 model", st3["params"]["model"] == "fake-vl", str(st3["params"]))
deadline = time.time() + 10
while time.time() < deadline:
    st3 = understand.status(jid3)
    if st3["status"] == "done":
        break
    time.sleep(0.02)
after = set(CALLS)
new_done = after - before
record("续跑只处理剩余素材（不重复）", len(new_done) == N - len(before) and not (new_done & before),
       f"剩余={N-len(before)} 新处理={len(new_done)}")
record("续跑完成状态 done", st3["status"] == "done", st3["status"])

# ---- 4. latest 返回最近 job ----
lat = understand.latest("/r")
record("latest 返回最近一次 job", lat and lat["job_id"] == jid3, lat and lat["job_id"])

# ---- 5. 重启中断恢复：把残留 running 标为 interrupted ----
with connect() as conn:
    conn.execute(
        "INSERT INTO understand_jobs(job_id,root,params_json,status,done,total,progress,created_at,updated_at) "
        "VALUES('stale1','/r','{}','running',3,8,'跑一半',?,?)",
        ("2026-01-01", "2026-01-01"),
    )
    conn.execute(
        "INSERT INTO understand_jobs(job_id,root,params_json,status,done,total,progress,created_at,updated_at) "
        "VALUES('stale2','/r','{}','queued',0,8,'排队',?,?)",
        ("2026-01-01", "2026-01-01"),
    )
    conn.commit()
n = understand.recover_stale()
stale = understand.status("stale1")
stale2 = understand.status("stale2")
record("recover_stale 标记数量正确", n == 2, f"n={n}")
record("残留 running → interrupted", stale["status"] == "interrupted", stale["status"])
record("残留 queued → interrupted", stale2["status"] == "interrupted", stale2["status"])
record("中断提示带断点信息", "3/8" in stale["progress"], stale["progress"])

# ---- 6. 并发保护：同 root 有活跃 job 时拒绝重复启动 ----
CALLS.clear()
DELAY = 0.03
r4 = understand.start("/r", model="fake-vl", do_asr=False)
r5 = understand.start("/r", model="fake-vl", do_asr=False)
record("同 root 重复启动被拒", r4.get("ok") is True and r5.get("ok") is False, f"{r4} | {r5}")
deadline = time.time() + 10
while time.time() < deadline:
    if understand.status(r4["jobId"])["status"] == "done":
        break
    time.sleep(0.02)

print(f"\n总计 {len(RESULTS)} 条，通过 {sum(1 for _, ok in RESULTS if ok)}，失败 {sum(1 for _, ok in RESULTS if not ok)}")
sys.exit(0 if all(ok for _, ok in RESULTS) else 1)
