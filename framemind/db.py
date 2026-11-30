from __future__ import annotations

import sqlite3
from contextlib import contextmanager

from .config import DB_PATH, ensure_home

SCHEMA = """
CREATE TABLE IF NOT EXISTS roots (
  root_path     TEXT PRIMARY KEY,
  volume_uuid   TEXT NOT NULL,
  last_scan_at  TEXT,
  enabled       INTEGER DEFAULT 1
);

CREATE TABLE IF NOT EXISTS videos (
  video_id        TEXT PRIMARY KEY,
  root_path       TEXT NOT NULL,
  volume_uuid     TEXT NOT NULL,
  abs_path        TEXT NOT NULL UNIQUE,
  original_name   TEXT NOT NULL,
  current_name    TEXT NOT NULL,
  size_bytes      INTEGER NOT NULL,
  sha256          TEXT,
  fingerprint     TEXT,
  recorded_at     TEXT,
  time_source     TEXT,
  duration_sec    REAL,
  width           INTEGER,
  height          INTEGER,
  fps             REAL,
  codec           TEXT,
  bit_rate        INTEGER,
  device_model    TEXT,
  orientation     TEXT,
  manual_notes    TEXT DEFAULT '',
  manual_tags     TEXT DEFAULT '',
  analysis_version INTEGER DEFAULT 1,
  created_at      TEXT,
  updated_at      TEXT,
  media_kind      TEXT DEFAULT 'video',  -- 'video' 视频 / 'image' 图片
  has_audio       INTEGER DEFAULT 0,     -- 是否有音轨（决定能否转录）
  content_text    TEXT DEFAULT ''        -- 统一内容层：画面+可信对白合并摘要
);

CREATE INDEX IF NOT EXISTS idx_videos_root ON videos(root_path);
CREATE INDEX IF NOT EXISTS idx_videos_recorded ON videos(recorded_at);

CREATE TABLE IF NOT EXISTS scan_runs (
  run_id        INTEGER PRIMARY KEY AUTOINCREMENT,
  root_path     TEXT NOT NULL,
  started_at    TEXT,
  finished_at   TEXT,
  files_found   INTEGER,
  files_new     INTEGER,
  files_changed INTEGER,
  files_deleted INTEGER,
  status        TEXT,
  error         TEXT
);

CREATE TABLE IF NOT EXISTS rename_plans (
  plan_id    INTEGER PRIMARY KEY AUTOINCREMENT,
  video_id   TEXT NOT NULL,
  old_path   TEXT NOT NULL,
  new_path   TEXT NOT NULL,
  status     TEXT,
  created_at TEXT,
  applied_at TEXT
);

CREATE VIRTUAL TABLE IF NOT EXISTS videos_fts USING fts5(
  video_id UNINDEXED,
  current_name,
  abs_path,
  manual_notes,
  manual_tags,
  content_text,
  content='videos',
  content_rowid='rowid',
  tokenize='trigram'
);

CREATE TRIGGER IF NOT EXISTS videos_fts_ai AFTER INSERT ON videos BEGIN
  INSERT INTO videos_fts(rowid, video_id, current_name, abs_path, manual_notes, manual_tags, content_text)
  VALUES (new.rowid, new.video_id, new.current_name, new.abs_path, new.manual_notes, new.manual_tags, new.content_text);
END;

CREATE TRIGGER IF NOT EXISTS videos_fts_ad AFTER DELETE ON videos BEGIN
  INSERT INTO videos_fts(videos_fts, rowid, video_id, current_name, abs_path, manual_notes, manual_tags, content_text)
  VALUES ('delete', old.rowid, old.video_id, old.current_name, old.abs_path, old.manual_notes, old.manual_tags, old.content_text);
END;

CREATE TRIGGER IF NOT EXISTS videos_fts_au AFTER UPDATE ON videos BEGIN
  INSERT INTO videos_fts(videos_fts, rowid, video_id, current_name, abs_path, manual_notes, manual_tags, content_text)
  VALUES ('delete', old.rowid, old.video_id, old.current_name, old.abs_path, old.manual_notes, old.manual_tags, old.content_text);
  INSERT INTO videos_fts(rowid, video_id, current_name, abs_path, manual_notes, manual_tags, content_text)
  VALUES (new.rowid, new.video_id, new.current_name, new.abs_path, new.manual_notes, new.manual_tags, new.content_text);
END;

CREATE TABLE IF NOT EXISTS tasks (
  task_id    TEXT PRIMARY KEY,
  video_id   TEXT NOT NULL,
  kind       TEXT,
  status     TEXT,
  model      TEXT,
  error      TEXT,
  updated_at TEXT
);

-- 自动理解 job 级记忆：进度/参数/取消请求落库，服务重启后可恢复或续跑
CREATE TABLE IF NOT EXISTS understand_jobs (
  job_id       TEXT PRIMARY KEY,
  root         TEXT NOT NULL,
  params_json  TEXT,
  status       TEXT NOT NULL,       -- queued/running/interrupted/cancelled/done
  done         INTEGER DEFAULT 0,
  total        INTEGER DEFAULT 0,
  progress_pct INTEGER DEFAULT 0,
  progress     TEXT DEFAULT '',
  failed_json  TEXT DEFAULT '[]',
  cancel_req   INTEGER DEFAULT 0,
  created_at   TEXT,
  updated_at   TEXT,
  finished_at  TEXT
);
CREATE INDEX IF NOT EXISTS idx_understand_jobs_root ON understand_jobs(root, created_at);

CREATE TABLE IF NOT EXISTS segments (
  segment_id   INTEGER PRIMARY KEY AUTOINCREMENT,
  video_id     TEXT NOT NULL,
  start        REAL,
  end          REAL,
  text         TEXT,        -- V0.2 转录占位
  speaker      TEXT,        -- V0.2 占位
  objective    TEXT,        -- V0.3 客观画面描述
  mood         TEXT,        -- V0.3 JSON 数组字符串
  edit_hint    TEXT,        -- V0.3 剪辑建议
  frame        TEXT,        -- V0.3 代表帧路径
  model        TEXT,        -- V0.3 分析模型 / V0.4 whisper-{model}
  analysis_version INTEGER DEFAULT 1,
  created_at   TEXT,
  kind         TEXT DEFAULT 'vision',  -- 'vision' 画面描述 / 'asr' 转录对白
  lang         TEXT                    -- 转录语言
);

CREATE INDEX IF NOT EXISTS idx_segments_video ON segments(video_id);

-- 场景级全文搜索：让「汽车在戈壁行驶」命中具体片段
CREATE VIRTUAL TABLE IF NOT EXISTS segments_fts USING fts5(
  video_id UNINDEXED,
  objective,
  mood,
  edit_hint,
  content='segments',
  content_rowid='segment_id',
  tokenize='trigram'
);

CREATE TRIGGER IF NOT EXISTS segments_fts_ai AFTER INSERT ON segments BEGIN
  INSERT INTO segments_fts(rowid, video_id, objective, mood, edit_hint)
  VALUES (new.segment_id, new.video_id, new.objective, new.mood, new.edit_hint);
END;

CREATE TRIGGER IF NOT EXISTS segments_fts_ad AFTER DELETE ON segments BEGIN
  INSERT INTO segments_fts(segments_fts, rowid, video_id, objective, mood, edit_hint)
  VALUES ('delete', old.segment_id, old.video_id, old.objective, old.mood, old.edit_hint);
END;

CREATE TRIGGER IF NOT EXISTS segments_fts_au AFTER UPDATE ON segments BEGIN
  INSERT INTO segments_fts(segments_fts, rowid, video_id, objective, mood, edit_hint)
  VALUES ('delete', old.segment_id, old.video_id, old.objective, old.mood, old.edit_hint);
  INSERT INTO segments_fts(rowid, video_id, objective, mood, edit_hint)
  VALUES (new.segment_id, new.video_id, new.objective, new.mood, new.edit_hint);
END;

CREATE TABLE IF NOT EXISTS persons (
  id            TEXT PRIMARY KEY,
  name          TEXT,
  face_embedding TEXT
);

CREATE TABLE IF NOT EXISTS embeddings (
  video_id TEXT NOT NULL,
  model    TEXT,
  vector   BLOB
);

-- 对话级全文搜索：让『欣姐说小时候喜欢红色』命中具体对白片段
CREATE VIRTUAL TABLE IF NOT EXISTS dialogue_fts USING fts5(
  video_id UNINDEXED,
  text,
  content='segments',
  content_rowid='segment_id',
  tokenize='trigram'
);

CREATE TRIGGER IF NOT EXISTS dialogue_fts_ai AFTER INSERT ON segments WHEN new.kind='asr' BEGIN
  INSERT INTO dialogue_fts(rowid, video_id, text)
  VALUES (new.segment_id, new.video_id, new.text);
END;
CREATE TRIGGER IF NOT EXISTS dialogue_fts_ad AFTER DELETE ON segments WHEN old.kind='asr' BEGIN
  INSERT INTO dialogue_fts(dialogue_fts, rowid, video_id, text)
  VALUES ('delete', old.segment_id, old.video_id, old.text);
END;
CREATE TRIGGER IF NOT EXISTS dialogue_fts_au AFTER UPDATE ON segments
WHEN old.kind='asr' OR new.kind='asr' BEGIN
  INSERT INTO dialogue_fts(dialogue_fts, rowid, video_id, text)
  VALUES ('delete', old.segment_id, old.video_id, old.text);
  INSERT INTO dialogue_fts(rowid, video_id, text)
  VALUES (new.segment_id, new.video_id, new.text);
END;
"""


def _migrate_videos(conn: sqlite3.Connection) -> None:
    """旧库补 media_kind / has_audio / content 列。"""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(videos)")}
    if "media_kind" not in cols:
        conn.execute("ALTER TABLE videos ADD COLUMN media_kind TEXT DEFAULT 'video'")
    if "has_audio" not in cols:
        conn.execute("ALTER TABLE videos ADD COLUMN has_audio INTEGER DEFAULT 0")
    if "content_text" not in cols:
        conn.execute("ALTER TABLE videos ADD COLUMN content_text TEXT DEFAULT ''")


def _migrate_segments(conn: sqlite3.Connection) -> None:
    """把旧版 segments 表补齐到最新结构，必须在建 FTS 触发器之前调用。"""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(segments)")}
    if "segment_id" not in cols:
        # 最旧表：video_id,start,end,text,speaker。重建以承接 FTS 触发器的 rowid 主键。
        conn.execute("ALTER TABLE segments RENAME TO segments_old")
        conn.execute("""
            CREATE TABLE segments (
              segment_id INTEGER PRIMARY KEY AUTOINCREMENT,
              video_id TEXT NOT NULL, start REAL, end REAL,
              text TEXT, speaker TEXT, objective TEXT, mood TEXT, edit_hint TEXT,
              frame TEXT, model TEXT, analysis_version INTEGER DEFAULT 1, created_at TEXT,
              kind TEXT DEFAULT 'vision', lang TEXT
            )
        """)
        conn.execute("""INSERT INTO segments(video_id,start,end,text,speaker)
                        SELECT video_id,start,end,text,speaker FROM segments_old""")
        conn.execute("DROP TABLE segments_old")
    else:
        # V0.3 → V0.4：补 kind / lang 列（转录对白与画面描述共存）
        if "kind" not in cols:
            conn.execute("ALTER TABLE segments ADD COLUMN kind TEXT DEFAULT 'vision'")
        if "lang" not in cols:
            conn.execute("ALTER TABLE segments ADD COLUMN lang TEXT")


def _drop_stale_videos_fts(conn: sqlite3.Connection) -> None:
    """旧版 videos_fts 缺 content_text 列 → 连同触发器删掉，让 base 重建。

    必须在 executescript(base) 之前调用：FTS5 不支持 ALTER ADD COLUMN，
    而 CREATE IF NOT EXISTS 对已存在的旧表无效。
    """
    try:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(videos_fts)")}
    except sqlite3.OperationalError:
        return  # 表不存在
    if cols and "content_text" not in cols:
        for trig in ("videos_fts_ai", "videos_fts_ad", "videos_fts_au"):
            conn.execute(f"DROP TRIGGER IF EXISTS {trig}")
        conn.execute("DROP TABLE IF EXISTS videos_fts")


def init_db() -> None:
    ensure_home()
    with connect() as conn:
        # 先删旧 FTS 结构，再建基础表（含新 videos_fts），再迁移数据，最后建剩余 FTS。
        _drop_stale_videos_fts(conn)
        base = SCHEMA.split("CREATE VIRTUAL TABLE IF NOT EXISTS segments_fts")[0]
        conn.executescript(base)
        _migrate_videos(conn)
        _migrate_segments(conn)
        # 剩余部分（segments_fts + 触发器 + 其它表）单独执行
        rest = "CREATE VIRTUAL TABLE IF NOT EXISTS segments_fts" + SCHEMA.split(
            "CREATE VIRTUAL TABLE IF NOT EXISTS segments_fts", 1)[1]
        conn.executescript(rest)
        # FTS 表新建/重建后为空，回填已有数据（触发器只对之后的写入生效）
        n = conn.execute("SELECT COUNT(*) AS n FROM videos_fts").fetchone()["n"]
        total = conn.execute("SELECT COUNT(*) AS n FROM videos").fetchone()["n"]
        if n == 0 and total > 0:
            conn.execute(
                "INSERT INTO videos_fts(rowid,video_id,current_name,abs_path,manual_notes,"
                "manual_tags,content_text) "
                "SELECT rowid,video_id,current_name,abs_path,manual_notes,manual_tags,content_text "
                "FROM videos"
            )
        conn.commit()


@contextmanager
def connect():
    conn = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()
