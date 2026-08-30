---
description: 接管已经存在并已开始实施的 ExecPlan，不重新运行 Codex Planner
argument-hint: "<plan-path> [--base-sha <commit>] [--task \"原始需求\"]"
---

把一个**已经存在的 ExecPlan** 注册到当前 Codex workflow。这个命令用于“Plan 已经生成、ZCode 已经开始实现、插件后来才安装”的中途接管场景。

严格执行：
1. `$ARGUMENTS` 的第一个非选项参数必须是现有 Plan 路径；不要重新调用 `/codex-plan`，不要让 Codex 重写 Plan。
2. 完整读取该 Plan，确认它属于当前项目并理解当前任务范围。
3. 如果用户在 `$ARGUMENTS` 中提供 `--task`，原样使用该原始需求；如果没有提供，则从 Plan 的 Purpose/Goal/任务描述中提炼一条简洁任务摘要，仅用于 review-context 导航，不得扩大 Plan 范围。
4. baseline：
   - 如果用户提供 `--base-sha <commit>`，使用它；它应当是 ZCode 开始执行该 Plan **之前**的 commit。
   - 如果没有提供 `--base-sha`，允许 bridge 默认采用当前 `HEAD`，但必须把输出中的 `BASELINE_CONFIDENCE: assumed` 和 WARNING 明确告诉用户。若实现过程中已经 commit 过代码，当前 HEAD 不是正确 baseline，此时应重新执行 adopt 并显式指定历史 base SHA。
5. 在项目根目录调用：
   - Linux/macOS: `.agent-workflow/bin/codex-workflow adopt --plan <plan> --task <任务摘要> [--base-sha <sha>]`
   - Windows: `.agent-workflow\bin\codex-workflow.cmd adopt --plan <plan> --task <任务摘要> [--base-sha <sha>]`
   安全传递参数，不要让 shell 重新解释用户任务文本。
6. 如果已有 `.agent-workflow/current.json`，bridge 默认拒绝覆盖。只有用户明确要求替换当前 workflow 时才使用 `--force`。
7. adopt 成功后，检查当前 `git status` / 与 `BASE_SHA` 的变更，并把现阶段已知实现进度写入 `.agent-workflow/zcode-implementation.md`：完成项、关键变更文件、已运行测试、deviation、未知/待完成项。对于不知道的测试结果必须写“未确认”，不要伪造。
8. 不自动触发 Codex Review，除非用户同时明确要求审核。用户可以继续实现，之后使用 `/codex-review`；或者使用 `/codex-implement` 继续执行并进入自动 Fresh Review/Fix 循环。

接管不会创建 Planner session。后续每轮 Review 仍使用全新的 Codex `gpt-5.6-sol` + `medium`、`read-only` session。
