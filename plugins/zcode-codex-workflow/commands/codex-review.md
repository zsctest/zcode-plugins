---
description: 使用全新 Codex Session 对当前 ZCode 实现进行一轮独立审核
---

对当前 active ExecPlan 执行一轮 Codex Review。

先把本轮实际完成的工作写入 `.agent-workflow/zcode-implementation.md`，至少包含：
- 已完成的 Plan milestone / step；
- 实际修改的关键文件；
- 执行过的测试/验证及结果；
- 与 Plan 的 deviation；
- 已知未完成项（如有）。

然后在项目根目录执行：
- Linux/macOS: `.agent-workflow/bin/codex-workflow review`
- Windows: `.agent-workflow\bin\codex-workflow.cmd review`

bridge 会在每轮审核前自动重建 `.agent-workflow/review-context.md`，然后启动一个**全新的** Codex CLI reviewer session；不会 resume Planner，也不会 resume 上一轮 Reviewer。Reviewer 固定使用 `gpt-5.6-sol` + `medium`、`read-only`。

处理结果：
- `VERDICT: APPROVED`：向用户报告审核通过，并指出 review 文件路径。
- `VERDICT: NEEDS_FIX`：读取输出给出的 `REVIEW_PATH`，完整读取该 review，把 Codex 指出的缺口和修复方案呈现给用户。本命令只审核，不自动修复。
- `VERDICT: INVALID` 或 ERROR：停止并报告原因，不把它当成审核通过。
