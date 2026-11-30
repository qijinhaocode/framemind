# FrameMind — V0.1 设计文档（本地 AI 素材库）

> 把没有被整理的视频，变成可以被理解、搜索和重新使用的影像资产。
> 本文只定义 **V0.1：元数据 + 文本搜索**。视觉理解、语音转录、语义搜索留到后续版本，接口在文末预留。

---

## 0. 已确认的决策（用户拍板）

| 决策点 | 选择 |
|---|---|
| 第一版数据源 | **先只做设计文档**，不碰真实素材（Elements 卷当前 I/O 卡住，EOS_DIGITAL 未挂载） |
| V0.1 范围 | **元数据提取 + 文本搜索**，不转录、不视觉分析 |
| 客户端形态 | **浏览器 UI + FastAPI**，不做 Tauri / Electron 打包 |

## 1. 实查事实与假设（诚实边界）

**已验证（2026-11-19）**
- `/Volumes/Elements` 挂载存在，4.5Ti / 已用 3.7Ti / 剩 838Gi，但 `ls` 与 `find` 均被 SIGTERM —— 卷当前无响应（休眠 / I/O 卡住 / 被占用），无法确认 `xinjiang30days/` 目录是否存在。
- `/Volumes/EOS_DIGITAL` **未挂载**。
- "379 个视频 / 167.5GB"在项目记忆中无记录，本轮无法核实。

**因此**：V0.1 的验收必须用**本地小样本**（建议 20 个视频），不能依赖外置盘。等盘恢复、数字核实后再接真实素材。

**明确覆盖不了的能力（不是 bug，是范围）**
- 「欣姐说……」—— 需要说话人分离 + 人脸聚类，V0.x 不做。
- 「有风声、没有人声的荒漠空镜」—— 需要音频事件分类，V0.x 不做。
- 「一个人在荒凉的地方感到孤独」—— 需要视觉摘要 + 语义向量，V0.3+ 才做。

---

## 2. 核心设计原则（继承原方案，逐条确认）

1. **不修改原始视频**：扫描、读元数据、生成旁路文件、重命名都提供预览/确认/撤销；原始文件与 SHA256 永久保留。
2. **旁路存储**：原视频（MP4/MOV 不动）+ JSON（理解）+ SRT（声音，V0.2+）+ SQLite（索引/搜索）。不创造新容器格式，不转 MKV。
3. **素材身份稳定**：`video_id` 永远不变；文件名可改、描述可改，身份不变。
4. **拍摄时间有优先级**：容器 CreationTime → QuickTime Metadata → EXIF → 文件名时间 → 文件系统时间（最后兜底）。
5. **增量可重跑**：每个任务独立记录状态，失败不重跑已完成步骤；换模型/升级不重复处理。
6. **客观与主观分离**：客观描述（画面有什么）/ 主观判断（情绪）/ 剪辑建议分开存，不混成一段话。

---

## 3. V0.1 范围

### 做
- 扫描指定目录，建立文件索引（不移动、不重命名原始文件）
- 文件唯一标识（SHA256）与变更检测（新增 / 修改 / 删除）
- ffprobe 提取元数据：时长、分辨率、帧率、编码、设备型号、方向、文件信息
- 拍摄时间按优先级解析（含文件名正则）
- 重命名建议预览 → 人工确认 → 执行 → 撤销
- SQLite FTS5 全文搜索（搜文件名 / 路径 / 人工备注 / 人工标签）
- 浏览器 UI：素材列表、搜索框、详情面板、重命名预览与确认

### 不做
- Whisper 转录、SRT、语音时间戳（V0.2）
- Qwen3-VL 抽帧 / 场景理解 / 摘要 / 标签（V0.3）
- 语义搜索 / Embedding / sqlite-vec（V0.4）
- 人物识别 / 人脸聚类 / 说话人分离（V0.5+）
- 音频事件分类（风声 / 人声判断）
- 桌面打包、Tauri / Electron、签名、notarization
- 云服务、用户登录、多端同步

### V0.1 的一句验收
> 把 20 个视频的目录交给系统，它能列出每个视频的真实拍摄时间与参数；搜「大海道」能命中文件名或人工备注；重命名可预览、可确认、可撤销；全程不改动任何原始视频的字节。

注意：V0.1 搜的是**文件名 / 路径 / 人工标注**，不是 AI 摘要 —— AI 摘要要等 V0.3。

---

## 4. 技术栈（V0.1）

| 层 | 选择 | 理由 |
|---|---|---|
| 视频信息 | ffprobe（FFmpeg） | 零 AI、零 Token、成熟可靠 |
| 数据库 | SQLite | 单文件、本地、无需服务 |
| 全文搜索 | SQLite FTS5，`tokenize='trigram'` | **中文必须用 trigram**：默认 unicode61 对中文分词无效 |
| 后端 | Python + FastAPI | 本地 HTTP，供浏览器 UI 调用 |
| 前端 | 静态 HTML + JS（单页） | 第一版不引构建工具，跟 bgm-grab 同形态 |
| 启动 | `start.command` / `python -m uvicorn` | 不做打包 |

依赖：`ffmpeg/ffprobe`、`Python 3.11+`、`fastapi`、`uvicorn`。V0.1 **不需要**任何 AI 模型、不需要 GPU、不需要联网。

---

## 5. 数据模型

### 5.1 目录结构（旁路文件，不改原视频）

```
素材根/
├── VID_20261015_103022.mp4        ← 原始文件，永不修改
├── VID_20261015_103022.json       ← 旁路元数据/理解（V0.1 写基础信息）
└── .framemind/                    ← 可选：索引数据库放这里
    └── index.db
```

或 SQLite 集中放 `~/.framemind/index.db`，按 volume UUID 区分多磁盘。

### 5.2 SQLite 表

```sql
-- 素材主表
CREATE TABLE videos (
  video_id        TEXT PRIMARY KEY,        -- 永久不变，如 v_000001
  volume_uuid     TEXT NOT NULL,           -- 多磁盘统一索引
  abs_path        TEXT NOT NULL UNIQUE,    -- 绝对路径
  original_name   TEXT NOT NULL,           -- 原始文件名，永久保留
  current_name    TEXT NOT NULL,           -- 当前文件名（重命名后更新）
  size_bytes      INTEGER NOT NULL,
  sha256          TEXT,                    -- 唯一标识，大文件可延后计算
  recorded_at     TEXT,                    -- 解析出的拍摄时间 ISO8601
  time_source     TEXT,                    -- 时间来源：creation_time/exif/filename/fs
  duration_sec    REAL,
  width           INTEGER,
  height          INTEGER,
  fps             REAL,
  codec           TEXT,
  device_model    TEXT,
  orientation     TEXT,                    -- 横屏/竖屏
  manual_notes    TEXT DEFAULT '',         -- 人工备注（可改）
  manual_tags     TEXT DEFAULT '',         -- 人工标签（可改）
  created_at      TEXT,
  updated_at      TEXT
);

-- 扫描记录：支持断点续传与变更检测
CREATE TABLE scan_runs (
  run_id       INTEGER PRIMARY KEY AUTOINCREMENT,
  root_path    TEXT NOT NULL,
  started_at   TEXT,
  finished_at  TEXT,
  files_found  INTEGER,
  files_new    INTEGER,
  files_changed INTEGER,
  files_deleted INTEGER,
  status       TEXT                        -- running/done/failed
);

-- 重命名计划：预览 → 确认 → 执行 → 撤销
CREATE TABLE rename_plans (
  plan_id     INTEGER PRIMARY KEY AUTOINCREMENT,
  video_id    TEXT NOT NULL,
  old_path    TEXT NOT NULL,
  new_path    TEXT NOT NULL,
  status      TEXT,                        -- preview/confirmed/applied/undone
  applied_at  TEXT
);

-- 全文搜索（中文用 trigram）
CREATE VIRTUAL TABLE videos_fts USING fts5(
  video_id UNINDEXED,
  current_name,
  abs_path,
  manual_notes,
  manual_tags,
  content='videos',
  content_rowid='rowid',
  tokenize='trigram'
);

-- 任务状态：V0.2+ 用，V0.1 先建表占位
CREATE TABLE tasks (
  task_id    TEXT PRIMARY KEY,
  video_id   TEXT NOT NULL,
  kind       TEXT,        -- metadata/thumbnail/transcribe/scene/vision/summary
  status     TEXT,        -- waiting/running/done/failed
  model      TEXT,        -- 用的模型版本
  error      TEXT,
  updated_at TEXT
);
```

### 5.3 旁路 JSON（每个视频一份）

```json
{
  "video_id": "v_000001",
  "original_filename": "VID_20261015_103022.mp4",
  "current_filename": "20261015_001_大海道_汽车驶入戈壁.mp4",
  "sha256": "…",
  "recorded_at": "2026-10-15T10:30:22",
  "time_source": "creation_time",
  "duration_sec": 155,
  "width": 3840, "height": 2160, "fps": 30,
  "device_model": "DJI Pocket 3",
  "manual_notes": "", "manual_tags": [],
  "analysis_version": 1,
  "analyzed_at": "2026-11-19"
}
```

`analysis_version` / 模型版本字段 V0.1 就带上，将来换模型可增量重跑。

---

## 6. 模块设计

### 6.1 Media Scanner（扫描器）

- 扫描根目录，不移动、不重命名文件。
- 以 `volume_uuid + abs_path` 为键；记录 `size + mtime` 做快速变更检测。
- SHA256 全量计算较慢：V0.1 默认**快速指纹**（size + mtime + 前 1MB 哈希），完整 SHA256 作为可选的深度校验命令（用户手动触发）。这点与原方案"用 SHA256 做稳定标识"略有取舍，写在这里避免误以为已做全量哈希。
- 支持：新文件发现、变动检测、已分析跳过、失败重试、扫描中断续跑。
- 外置盘离线：扫描记录保留，卷重新挂载后按 volume_uuid 复用，不重复入库。

### 6.2 Metadata Extractor（元数据）

用 `ffprobe -v quiet -print_format json -show_format -show_streams`：
- 时长、分辨率、帧率、编码、码率
- `format.tags.creation_time`、`stream.tags.creation_time`
- QuickTime Metadata：`com.apple.quicktime.creationdate`、`com.apple.quicktime.model` 等（在 tags 里找）

拍摄时间解析优先级（**逐条尝试，命中即停，记录来源**）：
1. `format.tags.creation_time`
2. `stream.tags.creation_time`
3. QuickTime `com.apple.quicktime.creationdate`
4. EXIF DateTimeOriginal（若容器内有）
5. 文件名正则：`VID_YYYYMMDD_HHMMSS`、`20261015_103022` 等
6. 文件系统 mtime（最后兜底，标 `time_source='fs'`）

解析出的时间统一转本地时区 ISO8601 存储。

### 6.3 Rename Planner（重命名）

命名结构：`YYYYMMDD_NNN_地点_内容摘要.mp4`（V0.1 地点/摘要来自**人工备注或文件名推断**，不来自 AI）。

严格流程，缺一不可：
```
原始文件名 → 生成建议 → 人工预览确认 → 执行重命名 → 可撤销
```
- 预览阶段**绝不写文件**。
- 执行前检查目标文件是否已存在，存在则拒绝并提示。
- 撤销：依据 `rename_plans` 的 old_path 恢复。
- 无论是否重命名，`original_name` 与 `video_id` 永久不变。

### 6.4 Search（文本搜索）

- FTS5 trigram 索引 `current_name / abs_path / manual_notes / manual_tags`。
- 查询支持多词 AND：如 `大海道 AND 欣姐`（在 V0.1 命中人工备注/文件名，不是 AI 摘要）。
- 搜索结果返回 `video_id + 路径 + 拍摄时间 + 片段信息（V0.3+）`。

### 6.5 Web UI（浏览器界面）

单页，三区布局（预留后续扩展）：
- 左：素材库树（按磁盘 / 日期 / 人工标签）
- 中：视频列表（缩略图、文件名、拍摄时间、参数）
- 右：详情面板（元数据、人工备注编辑、重命名预览、搜索结果定位）

V0.1 顶部搜索框即可用；点击结果打开/video 文件（调用系统默认播放器，用 `open`/`xdg-open`）。

---

## 7. 接口预留（为 V0.2+ 留路，V0.1 不实现）

| 版本 | 能力 | 依赖的预留 |
|---|---|---|
| V0.2 | Whisper 转录 + SRT + 语音时间戳 | `tasks` 表 `kind=transcribe`；片段表 `segments(video_id,start,end,text,speaker)` |
| V0.3 | Qwen3-VL 场景理解 / 摘要 / 标签 | 旁路 JSON 的 `scenes[]`、`summary`、`mood` 字段；**客观/主观/建议分开存** |
| V0.4 | 语义搜索 | `embeddings(video_id, model, vector)` 表 + sqlite-vec |
| V0.5 | 「欣姐说…」人物查询 | 说话人分离（pyannote）+ 人脸聚类；人物表 `persons(id, name, face_embedding)` |

V0.1 建表时把这些表和字段先建好（空表），避免将来改主表结构。

---

## 8. 验收判据（要能区分"做对了"与"碰巧没报错"）

用**本地 20 个视频样本**（自造或复制小文件），逐条确认：

1. **不碰原始文件**：扫描前后对所有 mp4 做哈希，字节级不变。
2. **数量正确**：索引记录数 = 目录内视频数，无重复、无遗漏。
3. **拍摄时间优先级**：构造 6 个样本，分别只带一种时间来源（creation_time / QuickTime / EXIF / 文件名 / fs / 无），验证每个都标对 `time_source` 且时间值正确。
4. **增量**：第二次扫描 `files_new=0`；改动一个文件的 mtime，标记为 changed。
5. **中文搜索**：搜「大海道」能命中人工备注里含该词的记录（验证 trigram 生效，不是空结果）。
6. **重命名可逆**：预览不改文件 → 确认后改名成功 → 撤销后文件名恢复原样；`original_name` 全程不变。
7. **多词查询**：`大海道 AND 欣姐` 只返回同时含两个词的记录。
8. **卷离线**：卸载测试卷后重启，索引记录仍在；重新挂载后不重复入库。

通过标准：8 条全绿。任何一条不过，不算 V0.1 完成。

---

## 9. 风险与成本（诚实说明）

- **外置盘是当前最大不确定性**：Elements 卷 I/O 卡住，EOS_DIGITAL 未挂载。V0.1 全在本地样本上验证，接真实盘前先确认健康。
- **"Local first" ≠ 零成本**：V0.1 只跑元数据，几分钟级；但 V0.2 转录 + V0.3 视觉将对 167.5GB 素材产生小时级计算 + 电力成本。别把"不消耗 Token"读成"免费"。
- **Qwen3-VL 4B 在 M3 Pro 上的实际吞吐未验证**：V0.3 前先用 20 个视频测速，再决定是否全量。
- **中文 FTS5**：必须用 trigram，默认 tokenizer 对中文无效 —— 这是会静默出错的坑，验收第 5 条就是防它。
- **全量 SHA256 性能**：大视频哈希慢，V0.1 用快速指纹，完整哈希作为手动命令。

---

## 10. 下一步（不在本次范围）

本文只是设计。等素材盘恢复、数据核实后：
1. 建 GitHub 仓库 + Project 看板（走 `project-init-story-flow`）
2. 建 `STORY-001 · V0.1 扫描与元数据索引` 卡
3. 按本文实现 → 8 条验收 → 用户验证 → 绑号 commit
4. V0.2~V0.5 按第 7 节接口预留逐版推进

---

## 11. 2026-11-19 补充决策与实现落点

用户补充边界：**真实场景由用户自己选文件夹**，工具只做整理结构与搜索入口，不再等待外置盘恢复。据此 V0.1 已在本地实现（未建 GitHub 仓库、未提交）。

**相对原设计的具体调整**
- 文件夹改为运行时选择：macOS 用原生 `choose folder` 对话框（`osascript`），其他系统手填绝对路径；增加 `roots` 表记住每个根目录的 `volume_uuid`（用 `st_dev`，Windows 用盘符）与最近扫描时间。
- `videos` 表增加 `root_path`（按根目录做增删检测）与 `fingerprint`（size + mtime_ns + 前 1MB SHA256）；全量 SHA256 仍为手动命令/按钮。
- 旁路 JSON 默认生成，路径为 `<视频>.json`（与原视频同目录），UI 可关。
- **中文搜索的隐藏坑**：FTS5 trigram 只索引 3 字符及以上，『欣姐』这类 2 字词无法命中。实现为混合搜索：≥3 字词走 FTS5 MATCH，<3 字词走 `LIKE` 兜底，多词用 AND 组合。这是本版能同时搜到两种词的关键。
- 拍摄时间来源实际出现 5 种标识：`creation_time` / `stream_creation_time` / `quicktime` / `exif` / `filename` / `fs`（比原设计更细，便于诊断）。

**实现文件**
```
framemind/
├── run.py                    # uvicorn，127.0.0.1:8790
├── requirements.txt
├── framemind/
│   ├── config.py             # APP_HOME/DB_PATH/VIDEO_EXTS
│   ├── db.py                 # schema + FTS5 触发器（external content）
│   ├── metadata.py           # ffprobe + 拍摄时间优先级解析
│   ├── scanner.py            # 扫描、指纹、增量、旁路 JSON
│   ├── rename.py             # 预览/确认/执行/撤销
│   ├── search.py             # FTS5 + LIKE 混合搜索
│   ├── picker.py             # 原生文件夹选择
│   └── api.py                # FastAPI + 随机 token（防本地 CSRF）
└── static/                   # 单页 UI：选目录/扫描/搜索/详情/重命名
```

**自测结果（2026-11-19）**
- `tests/test_acceptance.py`：用 ffmpeg 造 20 个 1 秒小样本，第 8 节 8 条判据 **8/8 PASS**。
- `tests/test_http.py`：通过真实 FastAPI 入口验证首页 token 注入、无 token 被 403 拒绝、扫描、中文搜索、重命名预览，**5/5 PASS**。
- 未覆盖：真实外置盘卸载/重挂（沙箱无法安全模拟）；只验证了「重启后记录仍在 + 重扫不重复入库」这一近似场景。
- 起点命令：`cd /Users/jinhaoqi/maxapp/framemind && .venv/bin/python run.py` → `http://127.0.0.1:8790`。
