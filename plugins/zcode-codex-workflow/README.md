# zcode-codex-workflow 0.3.1

把“Codex 规划 → ZCode 实现 → Fresh Codex 审核 → ZCode 修复”自动化，并支持**中途接管已经存在、甚至已经实施了一部分的 Plan**。

## 工作模式

### 新任务

```text
/codex-plan <需求>
  -> Planner P1 (gpt-5.6-sol / medium)
  -> ExecPlan
  -> /codex-implement
  -> ZCode implementation/tests
  -> Fresh Reviewer R1
  -> NEEDS_FIX -> ZCode Fix -> Fresh Reviewer R2
  -> APPROVED
```

### 中途接管已有 Plan

```text
已有 ExecPlan + ZCode 已实现一部分
  -> /codex-adopt <plan-path> [--base-sha <commit>]
  -> 登记 Plan / task / baseline
  -> 继续 /codex-implement 或直接 /codex-review
  -> Fresh Reviewer R1/R2/...
```

`/codex-adopt` **不会运行 Planner，不会重写 Plan，也不会 reset 当前工作区**。

## 固定 Codex 配置

Plan 与 Review 都显式使用：

```text
model = gpt-5.6-sol
reasoning effort = medium
```

实际参数：

```bash
--model gpt-5.6-sol -c model_reasoning_effort=medium
```

Planner 使用 `workspace-write` 以便按 `PLANS.md` 落盘 Plan；Reviewer 固定 `read-only`。

## Session 策略

- `/codex-plan` 创建一个 Planner Session，Plan 创建完后不再用于 Review。
- `/codex-adopt` 不创建 Planner Session，`planner_thread_id = null`。
- 每一轮 `/codex-review` 都创建新的 Reviewer Session。
- Reviewer R1/R2/R3 不 resume Planner，也不互相 resume。
- 所有 thread id 只保留用于审计。

## 精简 Review Context

每轮 review 前自动重建：

```text
.agent-workflow/review-context.md
```

只放：task、Plan 路径、base SHA、changed paths、ZCode 精简实现/测试摘要、上一轮 review 摘录和导航规则。不会把完整 diff/source 塞进 context。

事实源仍是：

```text
Requirement + ExecPlan + Repository + Git diff + Tests
```

## `/codex-adopt`

CLI 形式：

```bash
.agent-workflow/bin/codex-workflow adopt \
  --plan docs/plans/example.md \
  --task "原始开发需求" \
  --base-sha <implementation-before-commit>
```

Windows：

```bat
.agent-workflow\bin\codex-workflow.cmd adopt --plan docs\plans\example.md --task "原始开发需求" --base-sha <sha>
```

### Plan

`--plan` 必须指向当前 Git 项目内已经存在的文件。adopt 不调用 Codex Planner，也不修改该文件。

### Task

建议提供原始需求：

```text
/codex-adopt docs/plans/rbac.md --task "实现用户管理接口 RBAC"
```

ZCode 命令在未提供 task 时会先读 Plan，并从 Goal/Purpose/任务描述中提炼简洁任务摘要。CLI 本身如果仍未收到 task，则使用 Plan 路径作为最低限度的 task scope fallback。

### Baseline

最可靠：显式指定**开始实施该 Plan 之前**的 commit：

```text
/codex-adopt docs/plans/rbac.md --base-sha 58e4921
```

bridge 会验证 SHA 是有效 commit，并解析为完整 SHA。

如果省略 `--base-sha`：

```text
BASE_SHA = 当前 HEAD
BASELINE_SOURCE = current_head_at_adoption
BASELINE_CONFIDENCE = assumed
```

这只适合“本次实现全部还是未提交修改，HEAD 仍是实施前 commit”的情况。

如果 ZCode 已经提交过本次 Plan 的实现，必须重新 adopt：

```bash
codex-workflow adopt \
  --force \
  --plan <plan> \
  --task <task> \
  --base-sha <实施前commit>
```

否则 `git diff <base_sha>` 会漏掉已经进入当前 HEAD 的实现 commit。

### 中途接管时的审计快照

由于插件无法回到过去恢复“任务开始前的未提交 dirty state”，adopt 不伪造普通 Plan 的 baseline snapshot，而是单独记录**接管时状态**：

```text
.agent-workflow/adoption/
├── status-at-adoption.txt
└── untracked-at-adoption.json
```

真正 Review 的比较基线仍是 `base_sha`。

### 防误覆盖

如果已有：

```text
.agent-workflow/current.json
```

`adopt` 默认拒绝覆盖。只有明确要替换 active workflow 时使用 `--force`。

## ZCode Commands

### 创建新 Plan

```text
/codex-plan <开发需求>
```

Codex 完整读取项目 `PLANS.md` 并创建 ExecPlan，不实现代码。

如果 `.agent-workflow/current.json` 已存在（上一个 workflow 尚未归档），plan 默认拒绝覆盖并报错。先执行 `/codex-complete` 归档旧 workflow，或在明确要替换时对 bridge 追加 `--force`。

### 接管已有 Plan

```text
/codex-adopt <plan-path> [--base-sha <commit>] [--task "原始需求"]
```

适合插件安装前已经生成/实施了一部分的 Plan。

### 实施 + 自动审核/修复

```text
/codex-implement
```

ZCode 执行 active Plan，测试并写 `.agent-workflow/zcode-implementation.md`，随后 Fresh Review；NEEDS_FIX 时最多自动修复/复审 3 轮。

### 单轮审核

```text
/codex-review
```

更新精简 Review Context，然后启动新的 Codex reviewer；NEEDS_FIX 只展示缺口，不自动修复。

### 状态

```text
/codex-status
```

### 归档并结束

```text
/codex-complete
```

把当前 workflow 的全部状态（`current.json`、`task.md`、`zcode-implementation.md`、`review-context.md`、`plan-response.md`、`baseline/`、`adoption/`、`codex/`、`reviews/`）**移动**到 `.agent-workflow/archive/<timestamp>/`，然后清除 active 状态。归档后：

- 旧 review 轮次和审计记录完整保留，不会被下一个 Plan 的同名轮次文件覆盖；
- 未以 `APPROVED` 结束就归档时输出 WARNING；
- `bin/` launcher 与 `archive/` 保留，随后可干净地开始新的 `/codex-plan`。

CLI 形式：

```bash
.agent-workflow/bin/codex-workflow complete
```

## 本地状态

```text
.agent-workflow/
├── current.json
├── task.md
├── zcode-implementation.md
├── review-context.md
├── baseline/                  # /codex-plan 创建
├── adoption/                  # /codex-adopt 创建
│   ├── status-at-adoption.txt
│   └── untracked-at-adoption.json
├── codex/
├── reviews/
├── archive/                   # /codex-complete 归档
│   └── <timestamp>/           # 一次完整 workflow 的全部状态
└── bin/                       # SessionStart hook 生成的 launcher
```

普通 Planner workflow 的 `current.json` 包含 `planner_thread_id`；adopt workflow 中该字段为 `null`。

## 安装/升级

本压缩包是本地 Marketplace：

```text
zcode-codex-workflow-marketplace/
├── marketplace.json
└── plugins/zcode-codex-workflow/
```

在 ZCode：

1. `Settings -> Plugins -> Create -> Add marketplace`。
2. 选择**直接包含 `marketplace.json` 的目录**。
3. 安装/更新 `zcode-codex-workflow`。
4. **新建 ZCode Session**，让 `SessionStart` hook 重新生成项目 launcher。

如果 Marketplace 缓存旧版本，先 Refresh；仍不刷新则 Remove 后重新 Add。

SessionStart 创建：

```text
.agent-workflow/bin/codex-workflow
.agent-workflow/bin/codex-workflow.cmd
```

并把 `.agent-workflow/` 加到 `.git/info/exclude`，不修改 `.gitignore`。

## 前置条件

- Git repository
- 新 Plan 流程要求项目根有 `PLANS.md`
- `codex` CLI 已安装并登录
- Python 3 可用

```bash
codex --version
python3 --version
```
