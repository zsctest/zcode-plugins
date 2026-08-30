---
description: 查看当前 Codex Plan/Review workflow 状态
---

在项目根目录执行 workflow `status` 并简要解释当前状态。

- Linux/macOS: `.agent-workflow/bin/codex-workflow status`
- Windows: `.agent-workflow\bin\codex-workflow.cmd status`

重点显示：task、plan_path、status、review_round、last_review、review_context、Codex model/reasoning effort、adopted、base_sha、baseline_source/confidence、planner_thread_id、last_review_thread_id。说明 Planner thread 和各 Reviewer thread 只保留作审计；Review 不使用 resume。
