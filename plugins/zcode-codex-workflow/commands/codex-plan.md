---
description: 让 Codex CLI 按项目 PLANS.md 创建 ExecPlan
argument-hint: "<开发任务>"
---

把 `$ARGUMENTS` 作为本次开发任务，调用项目本地的 Codex workflow bridge 创建 Plan。

要求：
1. 在项目根目录执行。
2. Linux/macOS 优先执行 `.agent-workflow/bin/codex-workflow plan --task <任务>`；Windows 执行 `.agent-workflow\\bin\\codex-workflow.cmd plan --task <任务>`。
3. `<任务>` 必须作为一个完整参数安全传递，不要改写用户需求。
4. bridge 会显式使用 Codex CLI `gpt-5.6-sol` + `medium` reasoning，并要求 Codex 完整读取 `PLANS.md` 后只创建 Plan，不实现代码。
5. 成功后读取输出中的 `PLAN_PATH`，再读取该 Plan，向用户简要说明 Plan 已创建及路径；不要开始实现，除非用户同时明确要求实现。
6. 如果 `.agent-workflow/bin/codex-workflow` 不存在，提示用户新建一个 ZCode session 以触发插件 SessionStart 初始化；不要自行重写 workflow bridge。
7. 如果 bridge 报错 `Workflow state already exists`：说明已有 active workflow（可能是上一个未归档的任务）。向用户说明可选操作——先执行 `/codex-complete` 归档旧 workflow 后重新规划，或在用户明确确认覆盖后追加 `--force` 重跑。不要替用户决定覆盖进行中的 workflow。
