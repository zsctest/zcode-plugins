---
name: codex-plan-execution
description: 当 ZCode 需要执行由 Codex CLI 创建或通过 `/codex-adopt` 接管的 ExecPlan，并在实现后接受每轮全新 Codex CLI Session 的独立审核与缺口修复循环时使用。适用于项目根目录存在 PLANS.md 且 .agent-workflow/current.json 已记录 active Plan 的开发任务。
when_to_use: 用户要求执行当前 Codex Plan、继续实现 Plan、根据 Codex Review 修复，或完成 Plan→Implement→Fresh Review 闭环时。
metadata:
  version: "0.3.1"
---

# Goal

由 ZCode 承担实现者角色，严格执行 active ExecPlan（可由 Codex 创建，也可由 `/codex-adopt` 接管）；Codex CLI 只承担 Planner / Reviewer 角色。Planner Session 只用于规划；每轮 Review 都使用新的 Codex Session。

# Source of truth

优先级：
1. 用户当前需求；
2. 项目 `AGENTS.md`；
3. 项目 `PLANS.md`；
4. active ExecPlan；
5. 仓库实际代码、Git diff、测试/验证证据；
6. Codex Review；
7. ZCode 实现汇报与 `review-context.md`。

`zcode-implementation.md` 与 `review-context.md` 都只是导航/摘要，不是事实源。

# Execution rules

- 必须完整读取 active ExecPlan 后再实现。
- 按 Plan 的 milestone / acceptance criteria 执行，不静默缩减范围。
- 如果 Plan 与代码现实冲突，可做必要局部调整，但必须记录 deviation。
- 实现后运行 Plan 要求的验证和测试。
- 把精炼实现结果写入 `.agent-workflow/zcode-implementation.md`。
- 调用 `.agent-workflow/bin/codex-workflow review`（Windows 使用 `.cmd`）。bridge 会自动重建精简 `review-context.md`。
- 每轮 Review 必须是 fresh Codex session，不 resume Planner，不 resume 旧 Reviewer。
- NEEDS_FIX 时完整读取 review，逐项修复，并重新验证；随后再次 fresh review。
- 只有 Codex 返回 `VERDICT: APPROVED` 才视为完成。
- 自动 review/fix 最多 3 轮；仍不通过则停止并向用户报告剩余阻塞项。
- 不允许 ZCode 修改 review 文件来伪造通过状态。
