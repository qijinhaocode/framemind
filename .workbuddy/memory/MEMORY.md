# FrameMind 项目长期记忆

## 硬规则
- 需求走 GitHub Issue `STORY-NNN` + Project 看板；commit 首行绑号（`commit-msg`/`pre-push` 双 hook 强制，只校验格式）。
- 分支：`main` 直推。仓库公开：`qijinhaocode/framemind`。
- **AI 绝不自动 commit/push** —— 必须用户明确放行；被 hook 拦就改消息，别绕钩子。
- 交付前逐条对照 Issue 的验收范围；验收判据要能区分「做对了」与「碰巧没报错」。

## 定位与边界
- 本地素材理解台：盘点 → 自动理解（画面+对话）→ 统一内容 → 命名/搜索。
- **不修改原始文件**；旁路 db + sidecar；稳定 `video_id`；增量任务。
- 真实素材库在 `~/.framemind/index.db`，不进仓库。选文件夹由用户在 UI 里指定。

## 环境
- `.venv`（FastAPI + uvicorn）；`ffprobe` 系统安装；Ollama 本机 `localhost:11434`。
- 转录用 bilibili-batch-download venv 里的 mlx-whisper（HF 缓存）；画面 `qwen2.5vl:7b`；命名 `deepseek-r1:latest`。
- 服务端口 8790。

## 测试入口与回归基线
- `test_v04.py` 12/12；`test_v05.py` 8/8；`test_dialogue.py` 9/9；`test_scanner_dotfile.py` PASS。
- `test_acceptance.py` 20 条（V0.1）；`e2e_v04.py <素材目录>` 10 条真实端到端（需服务在 8790）。
