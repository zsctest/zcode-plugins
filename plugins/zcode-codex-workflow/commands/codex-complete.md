---
description: 归档当前 Codex workflow 的全部状态并清除 active workflow，为下一个 Plan 做准备
---

结束当前 workflow：把它的全部状态归档，然后清除 active 状态，让 `/codex-plan` 可以干净地开始新任务。

在项目根目录执行：

- Linux/macOS: `.agent-workflow/bin/codex-workflow complete`
- Windows: `.agent-workflow\bin\codex-workflow.cmd complete`

bridge 会把 `current.json`、`task.md`、`zcode-implementation.md`、`review-context.md`、`plan-response.md`、`baseline/`、`adoption/`、`codex/`、`reviews/` **移动**到 `.agent-workflow/archive/<timestamp>/`。归档是移动而非删除：旧 review 轮次和审计记录完整保留，且不会再被新 Plan 的同名轮次文件覆盖。`bin/` launcher 与 `archive/` 保留。

执行前先运行 `status`，向用户简要展示当前 task、review_round 和 status，确认这就是要结束的 workflow。

处理结果：

- 输出 `WORKFLOW_ARCHIVED` 后，向用户报告 `ARCHIVE_PATH`、`FINAL_STATUS`、`REVIEW_ROUNDS`，并说明之后可用 `/codex-plan` 开始新任务。
- 如果输出包含 WARNING（workflow 未以 APPROVED 结束），必须把该警告原样呈现给用户；未关闭的缺口仍记录在归档的 `reviews/` 中，由用户决定是否接受。
- 如果 bridge 报错 "No active workflow"，说明当前没有进行中的 workflow，直接告知用户即可。
- 本命令不修改 Git 仓库内的任何文件（ExecPlan、源码等），也不做 Git 提交。
