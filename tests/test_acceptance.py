"""FrameMind V0.1 验收自测：对应 DESIGN.md 第 8 节 8 条判据。

运行：.venv/bin/python tests/test_acceptance.py
"""
from __future__ import annotations

import hashlib
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HERE = Path(__file__).resolve().parent
TMP = Path(tempfile.mkdtemp(prefix="framemind-accept-"))
os.environ["FRAMEMIND_HOME"] = str(TMP / "home")
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))

from framemind import metadata, rename, scanner, search  # noqa: E402
from framemind.db import connect, init_db  # noqa: E402
from make_samples import build  # noqa: E402

SAMPLES = TMP / "samples"
RESULTS: list[tuple[str, bool, str]] = []


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def record(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'} | {name}" + (f" | {detail}" if detail else ""))


def set_notes(video_id: str, notes: str, tags: str) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE videos SET manual_notes=?, manual_tags=? WHERE video_id=?",
            (notes, tags, video_id),
        )
        conn.commit()


def all_videos() -> list[dict]:
    with connect() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM videos ORDER BY video_id")]


def main() -> int:
    init_db()
    build(SAMPLES)
    files = sorted(SAMPLES.glob("*.mp4"))
    before = {p.name: sha256(p) for p in files}

    # 1 + 2：扫描且不改原文件，数量正确
    summary = scanner.scan(str(SAMPLES), write_json=True)
    after = {p.name: sha256(p) for p in files}
    record("1 原始视频字节不变", before == after,
           f"扫描前后 {len(before)} 个文件哈希一致={before == after}")
    rows = all_videos()
    record("2 索引数量正确", summary["status"] == "done" and len(rows) == len(files) == 20,
           f"found={summary['files_found']} new={summary['files_new']} rows={len(rows)}")

    # 3：拍摄时间优先级（真实文件 3 种来源 + 解析器单测覆盖 quicktime/exif）
    sources = {}
    for r in rows:
        sources[r["time_source"]] = sources.get(r["time_source"], 0) + 1
    real_ok = sources.get("creation_time") == 10 and sources.get("filename") == 5 and sources.get("fs") == 5
    qt_info = {"format": {"tags": {"com.apple.quicktime.creationdate": "2026-10-20T09:00:00Z"}}, "streams": []}
    exif_info = {"format": {"tags": {"DateTimeOriginal": "2026:10:21 09:00:00"}}, "streams": []}
    qt_ok = metadata.parse_recorded_time(qt_info, "x.mp4")[1] == "quicktime"
    exif_ok = metadata.parse_recorded_time(exif_info, "x.mp4")[1] == "exif"
    record("3 拍摄时间优先级", real_ok and qt_ok and exif_ok,
           f"文件来源={sources} quicktime={qt_ok} exif={exif_ok}")

    # 4：增量扫描
    again = scanner.scan(str(SAMPLES), write_json=True)
    target = files[0]
    st = target.stat()
    os.utime(target, ns=(st.st_mtime_ns + 10_000_000_000, st.st_mtime_ns + 10_000_000_000))
    third = scanner.scan(str(SAMPLES), write_json=True)
    record("4 增量扫描", again["files_new"] == 0 and third["files_changed"] >= 1,
           f"二次新增={again['files_new']} 三次变更={third['files_changed']}")

    # 5：中文搜索（trigram）
    set_notes(rows[0]["video_id"], "大海道|汽车驶入戈壁", "汽车,戈壁")
    hit = search.search("大海道")
    record("5 中文 FTS5 搜索", hit["count"] >= 1 and any(
        "大海道" in (r["manual_notes"] or "") for r in hit["results"]),
        f"命中={hit['count']} 模式={hit['note']}")

    # 7：多词 AND（长词走 FTS，短词『欣姐』走 LIKE 兜底）
    for r in rows:
        set_notes(r["video_id"], "", "")
    set_notes(rows[1]["video_id"], "大海道|无人区", "欣姐")
    set_notes(rows[2]["video_id"], "欣姐|大海道", "对话")
    set_notes(rows[3]["video_id"], "大海道|公路", "汽车")
    both = search.search("大海道 AND 欣姐")
    ids = {r["video_id"] for r in both["results"]}
    expect = {rows[1]["video_id"], rows[2]["video_id"]}
    record("7 多词 AND 查询", ids == expect,
           f"返回={sorted(ids)} 期望={sorted(expect)}")

    # 6：重命名预览 → 确认 → 撤销
    snapshot_before = sorted((p.name, sha256(p)) for p in SAMPLES.glob("*.mp4"))
    pv = rename.preview(str(SAMPLES))
    snapshot_after_preview = sorted((p.name, sha256(p)) for p in SAMPLES.glob("*.mp4"))
    ap = rename.apply([p["plan_id"] for p in pv["plans"]])
    renamed = sorted(p.name for p in SAMPLES.glob("*.mp4"))
    first_plan = pv["plans"][0]
    ud = rename.undo(first_plan["plan_id"])
    restored = (SAMPLES / first_plan["old_path"].split("/")[-1]).exists()
    orig_unchanged = {r["original_name"] for r in all_videos()} == {p.name for p in files}
    record("6 重命名可逆", (
        snapshot_before == snapshot_after_preview
        and len(ap["applied"]) == 20
        and renamed != [n for n, _ in snapshot_before]
        and ud["ok"] and restored and orig_unchanged
    ), f"预览未写文件={snapshot_before == snapshot_after_preview} 应用={len(ap['applied'])} 撤销={ud['ok']}")

    # 8：重启后记录仍在 + 重新扫描不重复入库（真实卸载卷无法在沙箱模拟）
    reopened = all_videos()
    rescan = scanner.scan(str(SAMPLES), write_json=True)
    record("8 持久化与不重复入库", len(reopened) == 20 and rescan["files_new"] == 0,
           f"重启后记录={len(reopened)} 重扫新增={rescan['files_new']}（真实卸载未模拟）")

    failed = [r for r in RESULTS if not r[1]]
    print(f"\n总计 {len(RESULTS)} 条，通过 {len(RESULTS) - len(failed)}，失败 {len(failed)}")
    print(f"临时目录：{TMP}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
