# FrameMind V0.5 · 本地素材理解台

本地素材的「盘点 → 自动理解（画面+对话）→ 统一内容 → 命名/搜索」一条龙。**图片和视频都收**，你自己选文件夹，工具只整理结构与搜索入口，不碰外置盘、不改原始文件字节。

V0.5 新增：扫描收录图片（含 HEIC）；「自动理解全部」按钮一次串起画面理解 + 有音轨转录 + 对白幻觉过滤；统一内容层 `videos.content_text`，命名和搜索都基于它。

推理 100% 本地：转录用本机 mlx-whisper（Apple Silicon），画面理解与命名摘要用本机 Ollama，无云端 API、无 token 成本。

## 启动

```bash
cd /Users/jinhaoqi/maxapp/framemind
.venv/bin/python run.py
# 浏览器打开 http://127.0.0.1:8790
```

依赖已装在 `.venv`（FastAPI + uvicorn）；需系统有 `ffprobe`（FFmpeg）、本机 Ollama 在跑（默认 `localhost:11434`）。

## 完整工作流

1. **选文件夹 + 扫描**：点「选择文件夹…」或粘贴绝对路径 → 「扫描整理」。图片（jpg/heic/png…）和视频都入库，只读元数据，写 `~/.framemind/index.db`。macOS 的 `._` 伴生文件自动过滤。
2. **自动理解（主入口）**：点顶部「自动理解全部」→ 确认 → 后台逐素材跑：图片直接画面理解；视频切场景抽帧做画面理解，有音轨的顺带转录。无清晰人声产生的幻觉对白（重复字、水印字幕）自动过滤，不进内容层。每个素材完成后合成一句统一内容写进 `videos.content_text`。断点续跑，已理解的跳过。
3. **对话时间线 / 搜索**：顶部「对话时间线」看全库对白；搜索框切「搜对话」按对白定位；切「搜视频/片段」时也能命中统一内容层（画面描述+可信对白）。
4. **AI 命名**：点右侧「AI 生成摘要预览」——优先读统一内容层，用本地模型生成 `日期_序号_地点_摘要`。人工备注仍最高优先级。
5. **批量转录（可选精细控制）**：只想跑转录时点「批量转录」，API 支持 `videoIds` 挑着跑。单个素材也可选中点「分析画面」手动重跑画面理解；单文件转录见「🎙 语音转文字」。

## 本地模型

| 用途 | 模型 | 位置 |
|---|---|---|
| 语音转录 | mlx-community/whisper-small-mlx（默认） | bilibili-batch-download 的 venv（HF 缓存） |
| 画面描述 | qwen2.5vl:7b | 本机 Ollama |
| 命名摘要 | deepseek-r1:latest | 本机 Ollama（`FRAMEMIND_SUMMARY_MODEL` 可覆盖） |

Whisper 另有 tiny/base 已缓存、medium/large-v3 首次需下载。

## 边界

- 原始视频永久不修改；重命名的预览/确认/撤销均可逆，`original_name` 与 `video_id` 不变。
- 批量转录跳过「已有对白」是增量行为；换模型/换语言需勾「全部重转」。
- 命名摘要依赖该视频已有画面描述或对白；两者都没有时安全降级。
- 无说话人的对白不做说话人分离（speaker 字段仍为占位）。
- **重要边界**：无清晰人声的素材（风声/音乐/环境音，如相机短片、航拍）Whisper 会产生幻觉文字（重复字、把水印字幕当成台词）。这类素材的转录对白和基于对白的 AI 命名都不可靠，应改用「分析画面」后的画面描述来命名。批量转录前先按音轨/素材类型筛选。
- **重建库注意**：若需从备份重建 `index.db`，必须带上 `media_kind` / `has_audio` / `content_text` 三列，否则音轨状态全丢、自动理解不会转录任何对白。可用 `python tests/backfill_has_audio.py --root <目录>` 用 ffprobe 回填修正。

## 自动理解的进度 / 中断 / 续跑

「自动理解全部」跑起来后，页面顶部会出现进度条（百分比 + 当前素材名 + 成功/失败数）：

- **进度条**：job 进度落库 `understand_jobs`，刷新页面自动恢复轮询，不会丢进度。
- **停止**：点「停止」是优雅停止——当前素材完成后即止，不会硬杀线程写坏数据。
- **继续上次**：点「继续上次」用原参数重启，已理解的素材自动跳过（断点续跑）。刷新页面后这两个按钮仍在。
- **服务重启**：未跑完的 job 标记为「已中断」，不会假装还在跑，点「继续上次」接着跑。
- 同一文件夹同时只能跑一个理解任务（防止两个任务抢本地模型）。

监控进度也可命令行：`python tests/watch_understand.py <jobId>`。

## 自测

```bash
.venv/bin/python tests/test_understand_jobs.py     # 17 条：落库/取消/续跑/中断恢复/并发保护
.venv/bin/python tests/test_v04.py                 # 12 条确定性逻辑测试（无需服务）
.venv/bin/python tests/test_v05.py                 # 8 条：图片入库/内容层/自动理解调度
.venv/bin/python tests/test_dialogue.py            # 9 条：对白幻觉过滤
.venv/bin/python tests/test_scanner_dotfile.py     # ._ 伴生文件过滤 + 图片入库
.venv/bin/python tests/e2e_v04.py <素材目录>        # 10 条真实端到端（需服务在 8790）
.venv/bin/python tests/test_asr_api.py             # 单文件转录 API 6 条
.venv/bin/python tests/test_acceptance.py          # V0.1 元数据/搜索 20 条
```

## 开发流程

STORY 驱动：先建 `STORY-NNN` Issue 再动手，commit 首行绑号，`main` 直推。`commit-msg` / `pre-push` 双 hook 强制校验编号格式；AI 未经用户明确放行不得 commit/push。详见 `CONTRIBUTING.md`。

设计说明见 `DESIGN.md`。
