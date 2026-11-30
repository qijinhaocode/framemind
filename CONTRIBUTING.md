# 贡献约定（CONTRIBUTING）

本仓库采用 **STORY 驱动的 issue-driven 开发流程**：所有改动都要能回溯到一张 STORY 卡。

## 1. 分支模型

单人/小项目：`main` 直推，每个 commit 绑 `STORY-NNN`。

## 2. Commit 规范（git hook 强制）

首行必须含 `STORY-NNN`：

```
STORY-001: 初始化仓库与流程约定
```

- 一条提交只做一件事；无编号的提交会被 `commit-msg` / `pre-push` 拦截。
- 校验级别：**只校验编号格式**（不联网查 Issue 是否存在，避免网络误伤）。

## 3. 卡片与看板

- 先 `gh issue create --title "STORY-NNN · <feature>"`，再动手。
- 看板：待在 GitHub Web UI 手动新建 Project「FrameMind」后回填链接（CLI graphql 在沙箱不可用）。
  - 步骤：github.com → 头像 → Projects → New project → 起名 FrameMind → 关联本仓库。
  - 建好后把链接回填到这里，并把 `STORY-001` 卡片拖进 Done。
- 完成后把卡片拖到 Done。

## 4. AI 协作纪律

- **AI 绝不自动 commit/push** —— 必须用户明确放行。
- 未经用户验证不得提交。
- 被 hook 拦住就改 commit 消息，不要绕开钩子。
