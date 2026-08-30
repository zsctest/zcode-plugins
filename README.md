# Local ZCode Marketplace — zcode-codex-workflow 0.3.1

在 ZCode 中选择**本目录本身**：

`Settings -> Plugins -> Create -> Add marketplace`

必须选择直接包含 `marketplace.json` 的目录，然后安装/更新 `zcode-codex-workflow`，并新建一个 ZCode session。

v0.3.1：

- 新增 `/codex-complete` 与 bridge `complete` 子命令：把当前 workflow 全部状态移动归档到 `.agent-workflow/archive/<timestamp>/` 并清除 active 状态，旧 review 轮次不再被下一个 Plan 的同名轮次文件覆盖；
- `plan` 子命令增加 adopt 式防覆盖检查：已有 active workflow 时默认拒绝，需先归档或显式 `--force`。

v0.3.0：

- 新增 `/codex-adopt`：中途接管已有 ExecPlan，不重新 Planner、不改 Plan、不 reset 当前工作区；
- 支持显式历史 `base_sha`，未指定时使用当前 HEAD 并标记 `assumed`；
- adopt 单独保存“接管时状态”，避免伪装成任务开始前 baseline；
- Planner 与每轮 Reviewer 仍全部隔离；Reviewer 每轮 fresh session；
- Review Context 继续保持精简，只作导航索引。

Marketplace source 使用：

```json
"source": "./plugins/zcode-codex-workflow"
```
