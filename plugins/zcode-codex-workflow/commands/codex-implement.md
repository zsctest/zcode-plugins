---
description: ZCode 执行当前 active ExecPlan，并用全新 Codex Reviewer 循环审核/修复
skills: codex-plan-execution
---

执行当前 Codex workflow 的 active Plan，并完成“实现 → Fresh Codex Review → 修复 → Fresh Codex Review”闭环。

严格执行：
1. 在项目根目录运行 workflow `status`，获得 `plan_path`、当前状态和 review round。
2. 完整读取 `plan_path`；同时遵守项目 AGENTS.md 和该 ExecPlan 引用的约束。
3. 由你（ZCode）实施 Plan。Codex 在本阶段不负责写实现代码。
4. 执行 Plan 要求的测试和验证。
5. 将实际实现汇报写到 `.agent-workflow/zcode-implementation.md`，包含完成项、关键文件、测试结果、deviation、剩余风险。保持精炼，只记录审核真正需要的信息。
6. 调用 workflow `review`：
   - Linux/macOS: `.agent-workflow/bin/codex-workflow review`
   - Windows: `.agent-workflow\bin\codex-workflow.cmd review`
   bridge 会自动生成/更新精简 `.agent-workflow/review-context.md`，并为该轮审核启动全新 Codex session。
7. 如果 `VERDICT: NEEDS_FIX`：
   - 完整读取 `REVIEW_PATH`；
   - 只针对 review 中尚未关闭的缺口实施修复；
   - 重新运行相关测试；
   - 更新 `.agent-workflow/zcode-implementation.md`；
   - 再次调用 `review`。下一轮仍使用新的 Codex reviewer session。
8. 最多自动执行 3 轮 review。3 轮后仍为 NEEDS_FIX 时停止自动修改，向用户报告剩余缺口和最后 review 路径。
9. 只有收到 `VERDICT: APPROVED` 才把本次任务报告为完成。
10. 不要伪造 Codex 的 verdict，不要把你自己的判断替代 Codex Review。

`status` 命令：
- Linux/macOS: `.agent-workflow/bin/codex-workflow status`
- Windows: `.agent-workflow\bin\codex-workflow.cmd status`
