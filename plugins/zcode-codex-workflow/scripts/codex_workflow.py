#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

MODEL = "gpt-5.6-sol"
REASONING_EFFORT = "medium"
STATE_DIR = ".agent-workflow"
STATE_FILE = "current.json"
IMPLEMENTATION_REPORT = "zcode-implementation.md"
REVIEW_CONTEXT = "review-context.md"
MAX_IMPLEMENTATION_REPORT_CHARS = 3500
MAX_PREVIOUS_REVIEW_CHARS = 3500
MAX_CHANGED_PATHS = 60


class WorkflowError(RuntimeError):
    pass


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def run_capture(args: list[str], cwd: Path, check: bool = True) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        args,
        cwd=str(cwd),
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        errors="replace",
    )
    if check and proc.returncode != 0:
        raise WorkflowError(
            f"Command failed ({proc.returncode}): {' '.join(args)}\n{proc.stderr.strip()}"
        )
    return proc


def find_project_root(start: Path | None = None) -> Path:
    start = (start or Path.cwd()).expanduser().resolve()
    proc = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        cwd=str(start),
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        raise WorkflowError("Current directory is not inside a Git repository.")
    return Path(proc.stdout.strip()).resolve()


def workflow_dir(root: Path) -> Path:
    path = root / STATE_DIR
    path.mkdir(parents=True, exist_ok=True)
    return path


def ensure_local_git_exclude(root: Path) -> None:
    git_dir = root / ".git"
    if not git_dir.is_dir():
        return
    exclude = git_dir / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    existing = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
    if ".agent-workflow/" not in existing.splitlines():
        with exclude.open("a", encoding="utf-8") as fh:
            if existing and not existing.endswith("\n"):
                fh.write("\n")
            fh.write("\n# ZCode Codex workflow local state\n.agent-workflow/\n")


def state_path(root: Path) -> Path:
    return workflow_dir(root) / STATE_FILE


def normalize_state(state: dict[str, Any]) -> dict[str, Any]:
    # v0.1.x stored the Planner thread as codex_thread_id and resumed it for reviews.
    # v0.2 keeps it only for audit and always starts fresh Reviewer sessions.
    if "planner_thread_id" not in state and state.get("codex_thread_id"):
        state["planner_thread_id"] = state["codex_thread_id"]
    state.setdefault("review_threads", [])
    if int(state.get("version", 1)) < 3:
        state["version"] = 3
    return state


def load_state(root: Path) -> dict[str, Any]:
    path = state_path(root)
    if not path.exists():
        raise WorkflowError("No active workflow. Run /codex-plan for a new task or /codex-adopt for an existing Plan.")
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(state, dict):
            raise WorkflowError(f"Workflow state must be a JSON object: {path}")
        return normalize_state(state)
    except (OSError, json.JSONDecodeError) as exc:
        raise WorkflowError(f"Cannot read workflow state: {path}: {exc}") from exc


def save_state(root: Path, state: dict[str, Any]) -> None:
    path = state_path(root)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def git(root: Path, *args: str, check: bool = True) -> str:
    return run_capture(["git", *args], cwd=root, check=check).stdout


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def snapshot_baseline(root: Path) -> dict[str, Any]:
    base_sha = git(root, "rev-parse", "HEAD").strip()
    wd = workflow_dir(root)
    baseline = wd / "baseline"
    baseline.mkdir(parents=True, exist_ok=True)

    status = git(root, "status", "--short", "--untracked-files=all")
    diff = git(root, "diff", "--binary", "HEAD")
    (baseline / "initial.status").write_text(status, encoding="utf-8")
    (baseline / "initial.diff").write_text(diff, encoding="utf-8")

    untracked_raw = git(root, "ls-files", "--others", "--exclude-standard")
    untracked: list[dict[str, str]] = []
    for rel in [line for line in untracked_raw.splitlines() if line.strip()]:
        p = root / rel
        if p.is_file():
            try:
                digest = sha256_file(p)
            except OSError:
                digest = "unreadable"
            untracked.append({"path": rel, "sha256": digest})
    (baseline / "initial.untracked.json").write_text(
        json.dumps(untracked, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    return {
        "base_sha": base_sha,
        "dirty_at_start": bool(status.strip()),
        "baseline_status": f"{STATE_DIR}/baseline/initial.status",
        "baseline_diff": f"{STATE_DIR}/baseline/initial.diff",
        "baseline_untracked": f"{STATE_DIR}/baseline/initial.untracked.json",
    }


def resolve_commit(root: Path, raw: str) -> str:
    raw = raw.strip()
    if not raw:
        raise WorkflowError("Base SHA must not be empty.")
    proc = run_capture(["git", "rev-parse", "--verify", f"{raw}^{{commit}}"], cwd=root, check=False)
    if proc.returncode != 0:
        raise WorkflowError(f"Base SHA is not a valid commit: {raw}")
    return proc.stdout.strip()


def snapshot_adoption(root: Path) -> dict[str, Any]:
    """Record the current repository state at adoption time for audit only.

    These files are intentionally not called the task baseline: adoption can happen
    after implementation has already started, so the pre-task dirty state cannot be
    reconstructed reliably. The selected base_sha remains the review comparison base.
    """
    wd = workflow_dir(root)
    adoption = wd / "adoption"
    adoption.mkdir(parents=True, exist_ok=True)

    status = git(root, "status", "--short", "--untracked-files=all")
    (adoption / "status-at-adoption.txt").write_text(status, encoding="utf-8")

    untracked_raw = git(root, "ls-files", "--others", "--exclude-standard")
    untracked: list[dict[str, str]] = []
    for rel in [line for line in untracked_raw.splitlines() if line.strip()]:
        p = root / rel
        if p.is_file():
            try:
                digest = sha256_file(p)
            except OSError:
                digest = "unreadable"
            untracked.append({"path": rel, "sha256": digest})
    (adoption / "untracked-at-adoption.json").write_text(
        json.dumps(untracked, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    return {
        "adoption_status": f"{STATE_DIR}/adoption/status-at-adoption.txt",
        "adoption_untracked": f"{STATE_DIR}/adoption/untracked-at-adoption.json",
        "adoption_dirty": bool(status.strip()),
        "adopted_at": now_iso(),
    }


def codex_executable() -> str:
    value = shutil.which("codex")
    if not value:
        raise WorkflowError("codex CLI not found in PATH. Install/login to Codex CLI first.")
    return value


def codex_version(root: Path) -> str:
    exe = codex_executable()
    proc = _run_platform_command([exe, "--version"], root)
    text = (proc.stdout or proc.stderr).strip()
    return text or "unknown"


def _run_platform_command(args: list[str], cwd: Path, stdin_text: str | None = None) -> subprocess.CompletedProcess[str]:
    if os.name == "nt" and args[0].lower().endswith((".cmd", ".bat")):
        cmdline = subprocess.list2cmdline(args)
        command: list[str] = ["cmd.exe", "/d", "/s", "/c", cmdline]
    else:
        command = args
    return subprocess.run(
        command,
        cwd=str(cwd),
        text=True,
        input=stdin_text,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, "NO_COLOR": "1"},
    )


def parse_jsonl_events(text: str) -> tuple[str | None, list[str]]:
    thread_id: str | None = None
    messages: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("type") == "thread.started":
            thread_id = event.get("thread_id") or event.get("threadId") or thread_id
        if event.get("type") == "item.completed":
            item = event.get("item") or {}
            if item.get("type") == "agent_message" and isinstance(item.get("text"), str):
                messages.append(item["text"])
    return thread_id, messages


def invoke_codex(
    root: Path,
    prompt: str,
    *,
    sandbox: str,
    log_prefix: str,
) -> tuple[str, str]:
    exe = codex_executable()
    args = [
        exe,
        "exec",
        "--model",
        MODEL,
        "-c",
        f"model_reasoning_effort={REASONING_EFFORT}",
        "--sandbox",
        sandbox,
        "--color",
        "never",
        "--json",
        "-C",
        str(root),
    ]
    # v0.2 invariant: every Codex invocation is a fresh CLI session. Planner is
    # one planning session; every Reviewer round is independently fresh.
    args += [prompt]

    proc = _run_platform_command(args, root)
    log_dir = workflow_dir(root) / "codex"
    log_dir.mkdir(parents=True, exist_ok=True)
    (log_dir / f"{log_prefix}.jsonl").write_text(proc.stdout, encoding="utf-8")
    (log_dir / f"{log_prefix}.stderr.log").write_text(proc.stderr, encoding="utf-8")

    if proc.returncode != 0:
        raise WorkflowError(
            f"Codex CLI failed ({proc.returncode}). See {STATE_DIR}/codex/{log_prefix}.stderr.log\n"
            f"{proc.stderr.strip()}"
        )

    thread_id, messages = parse_jsonl_events(proc.stdout)
    if not thread_id:
        raise WorkflowError(
            f"Codex JSONL did not contain thread.started. See {STATE_DIR}/codex/{log_prefix}.jsonl"
        )
    final_message = messages[-1] if messages else ""
    return thread_id, final_message


def safe_relative_path(root: Path, raw: str) -> str | None:
    raw = raw.strip().strip("`\"'")
    if not raw:
        return None
    path = Path(raw)
    if path.is_absolute():
        resolved = path.resolve()
    else:
        resolved = (root / path).resolve()
    try:
        rel = resolved.relative_to(root)
    except ValueError:
        return None
    if resolved.exists() and resolved.is_file():
        return rel.as_posix()
    return None


def extract_plan_path(root: Path, message: str) -> str | None:
    patterns = [
        r"(?im)^\s*PLAN_PATH\s*:\s*(.+?)\s*$",
        r"(?im)^\s*Plan path\s*:\s*(.+?)\s*$",
    ]
    for pattern in patterns:
        match = re.search(pattern, message)
        if match:
            candidate = safe_relative_path(root, match.group(1))
            if candidate:
                return candidate
    return None


def changed_markdown_candidates(root: Path, before_status: str) -> list[str]:
    before = set(before_status.splitlines())
    after_lines = git(root, "status", "--short", "--untracked-files=all").splitlines()
    candidates: list[str] = []
    for line in after_lines:
        if line in before or len(line) < 4:
            continue
        rel = line[3:].strip()
        if " -> " in rel:
            rel = rel.split(" -> ", 1)[1]
        if rel.lower().endswith(".md") and Path(rel).name not in {"PLANS.md", "AGENTS.md", "README.md"}:
            if (root / rel).is_file():
                candidates.append(Path(rel).as_posix())
    return sorted(set(candidates))


def planning_prompt(task: str) -> str:
    return f"""You are the planning role in a two-agent development workflow.

User task:
{task}

Planning contract:
1. Read all applicable AGENTS.md instructions first.
2. Read the repository's PLANS.md in full. PLANS.md is the authoritative specification for how an ExecPlan must be researched, written, structured, maintained, and stored.
3. Inspect the repository deeply enough to create an executable plan.
4. This turn is PLANNING ONLY. Do not implement the requested feature/fix and do not modify source code, tests, configuration, generated artifacts, or unrelated documentation.
5. Create the ExecPlan file on disk exactly as PLANS.md requires. If PLANS.md does not specify a location, use .agent-workflow/plans/<descriptive-slug>.md.
6. Make the plan self-contained enough that a different coding agent (ZCode) can execute it without relying on your hidden context.
7. Your final response must end with an exact relative path line in this format:
   PLAN_PATH: path/to/plan.md

Do not replace PLANS.md with your own planning format; obey it.
"""


def _read_excerpt(path: Path, max_chars: int) -> str:
    if not path.exists() or not path.is_file():
        return "(not present)"
    try:
        text = path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError as exc:
        return f"(unreadable: {exc})"
    if not text:
        return "(empty)"
    if len(text) <= max_chars:
        return text
    return text[:max_chars].rstrip() + "\n... [truncated by workflow bridge]"


def _status_paths(status_text: str) -> list[str]:
    paths: list[str] = []
    for line in status_text.splitlines():
        if len(line) < 4:
            continue
        rel = line[3:].strip()
        if " -> " in rel:
            rel = rel.split(" -> ", 1)[1]
        rel = Path(rel).as_posix()
        if rel.startswith(f"{STATE_DIR}/"):
            continue
        paths.append(rel)
    return paths


def current_changed_paths(root: Path, state: dict[str, Any]) -> list[str]:
    paths: set[str] = set()
    status = git(root, "status", "--short", "--untracked-files=all")
    paths.update(_status_paths(status))

    base_sha = state.get("base_sha")
    if base_sha:
        diff_names = git(root, "diff", "--name-only", str(base_sha), check=False)
        for rel in diff_names.splitlines():
            rel = rel.strip()
            if rel and not rel.startswith(f"{STATE_DIR}/"):
                paths.add(Path(rel).as_posix())
    return sorted(paths)


def build_review_context(state: dict[str, Any], root: Path) -> str:
    wd = workflow_dir(root)
    report_rel = f"{STATE_DIR}/{IMPLEMENTATION_REPORT}"
    report_excerpt = _read_excerpt(root / report_rel, MAX_IMPLEMENTATION_REPORT_CHARS)
    changed = current_changed_paths(root, state)
    shown = changed[:MAX_CHANGED_PATHS]
    changed_text = "\n".join(f"- {p}" for p in shown) if shown else "- (no changed paths detected)"
    if len(changed) > MAX_CHANGED_PATHS:
        changed_text += f"\n- ... and {len(changed) - MAX_CHANGED_PATHS} more paths"

    previous_review_rel = state.get("last_review")
    if previous_review_rel:
        previous_excerpt = _read_excerpt(root / previous_review_rel, MAX_PREVIOUS_REVIEW_CHARS)
        previous_section = f"""## Previous review

Path: `{previous_review_rel}`

Historical evidence only. Verify fixes independently and do not limit the new review to these findings.

```text
{previous_excerpt}
```
"""
    else:
        previous_section = "## Previous review\n\nNone. This is the first independent review round.\n"

    if state.get("adopted"):
        baseline_source = state.get("baseline_source", "explicit")
        confidence = state.get("baseline_confidence", "unknown")
        baseline_note = (
            "This workflow was adopted after implementation had already started. "
            "The pre-task working-tree snapshot is unavailable. Treat the selected base commit as the comparison baseline "
            "and inspect the actual current repository/diff. "
            f"Baseline source: {baseline_source}; confidence: {confidence}."
        )
        baseline_artifacts = (
            f"- State at adoption: `{state.get('adoption_status', '(not recorded)')}`\n"
            f"- Untracked snapshot at adoption: `{state.get('adoption_untracked', '(not recorded)')}`"
        )
    else:
        baseline_note = (
            "The working tree was already dirty before planning. Use the saved baseline snapshots to distinguish pre-existing changes from ZCode changes."
            if state.get("dirty_at_start")
            else "The working tree baseline was clean before planning."
        )
        baseline_artifacts = (
            f"- Baseline status: `{state.get('baseline_status', '(not recorded)')}`\n"
            f"- Baseline diff: `{state.get('baseline_diff', '(not recorded)')}`\n"
            f"- Baseline untracked snapshot: `{state.get('baseline_untracked', '(not recorded)')}`"
        )

    context = f"""# Review Context

This file is a compact index for a fresh Codex reviewer session. It is not proof of correctness. The repository, Git diff, ExecPlan, and test evidence remain authoritative.

## Task

{state['task']}

## ExecPlan

- Plan: `{state['plan_path']}`

## Git baseline

- Base commit: `{state['base_sha']}`
{baseline_artifacts}
- Note: {baseline_note}

## Changed paths

{changed_text}

## ZCode implementation / verification summary

Source: `{report_rel}`

```text
{report_excerpt}
```

{previous_section}
## Reviewer instructions

- Treat this file as a navigation aid, not as evidence that work is complete.
- Read applicable `AGENTS.md` instructions and the ExecPlan.
- Inspect the actual current diff/status and relevant source/tests.
- Re-check previous findings if present, but perform a full independent review for new gaps.
- Avoid broad repository rediscovery unless needed to verify a requirement or architectural dependency.
"""
    context_path = wd / REVIEW_CONTEXT
    context_path.write_text(context, encoding="utf-8")
    return context_path.relative_to(root).as_posix()


def review_prompt(state: dict[str, Any], root: Path, context_path: str) -> str:
    return f"""You are a fresh, independent code reviewer. You did not participate in the planner session or any previous review session. Do not modify files.

Start by reading:
1. all applicable AGENTS.md instructions;
2. the compact review index at {context_path};
3. the ExecPlan referenced by that index.

Then inspect the actual repository state, current Git diff/status relative to the recorded baseline, and only the source/tests/configuration needed to verify the task and ExecPlan. The review-context file and ZCode implementation report are navigation aids, not proof. If a previous review is summarized there, independently verify whether those findings are fixed and also search for new gaps. Do not restrict the review to prior findings.

Check especially for omitted Plan obligations/acceptance criteria, incorrect behavior or edge cases, architectural regressions, missing error handling, security/authorization regressions, missing or weak tests/verification, compatibility regressions, and unrelated scope expansion.

Output contract:
- First non-empty line MUST be exactly one of:
  VERDICT: APPROVED
  VERDICT: NEEDS_FIX
- If APPROVED, briefly state the repository/test evidence that closes the Plan.
- If NEEDS_FIX, provide only concrete remaining gaps. For every gap include: severity, file/location, problem, why it matters, exact repair approach, and verification command/criterion.
- The repair instructions are for ZCode to implement next.
- Do not edit any files.
"""

def command_plan(args: argparse.Namespace) -> int:
    root = find_project_root(Path(args.project) if args.project else None)
    ensure_local_git_exclude(root)
    plans_md = root / "PLANS.md"
    if not plans_md.exists():
        raise WorkflowError(f"PLANS.md not found at project root: {plans_md}")

    if args.task_file:
        task = Path(args.task_file).expanduser().read_text(encoding="utf-8").strip()
    else:
        task = (args.task or "").strip()
    if not task:
        raise WorkflowError("A non-empty task is required.")

    # Mirror the adopt guard: refuse to silently replace an in-flight workflow.
    # Must run before snapshot_baseline/invoke_codex so a refused plan costs no
    # Codex session and leaves the existing state untouched.
    existing = state_path(root)
    if existing.exists() and not args.force:
        raise WorkflowError(
            f"Workflow state already exists at {STATE_DIR}/{STATE_FILE}. "
            "Run /codex-status to inspect it, archive it with the complete command, "
            "or rerun plan with --force if you intentionally want to replace it."
        )

    wd = workflow_dir(root)
    before_status = git(root, "status", "--short", "--untracked-files=all")
    baseline = snapshot_baseline(root)
    task_file = wd / "task.md"
    task_file.write_text(task + "\n", encoding="utf-8")

    thread_id, final_message = invoke_codex(
        root,
        planning_prompt(task),
        sandbox="workspace-write",
        log_prefix="plan",
    )
    (wd / "plan-response.md").write_text(final_message + "\n", encoding="utf-8")

    plan_path = extract_plan_path(root, final_message)
    if not plan_path:
        candidates = changed_markdown_candidates(root, before_status)
        if len(candidates) == 1:
            plan_path = candidates[0]
        else:
            raise WorkflowError(
                "Codex created a plan session but the Plan path could not be identified. "
                f"Expected final line 'PLAN_PATH: <path>'. Candidates: {candidates}. "
                f"See {STATE_DIR}/plan-response.md and {STATE_DIR}/codex/plan.jsonl."
            )

    state: dict[str, Any] = {
        "version": 3,
        "task": task,
        "task_file": f"{STATE_DIR}/task.md",
        "plan_path": plan_path,
        "planner_thread_id": thread_id,
        "review_threads": [],
        "model": MODEL,
        "reasoning_effort": REASONING_EFFORT,
        "codex_version": codex_version(root),
        "review_round": 0,
        "status": "planned",
        "created_at": now_iso(),
        "updated_at": now_iso(),
        **baseline,
    }
    save_state(root, state)

    print("PLAN_CREATED")
    print(f"PLAN_PATH: {plan_path}")
    print(f"PLANNER_THREAD_ID: {thread_id}")
    print(f"MODEL: {MODEL}")
    print(f"REASONING_EFFORT: {REASONING_EFFORT}")
    if state["dirty_at_start"]:
        print("WARNING: working tree was dirty before planning; baseline snapshots were saved.")
    return 0


def command_adopt(args: argparse.Namespace) -> int:
    root = find_project_root(Path(args.project) if args.project else None)
    ensure_local_git_exclude(root)
    wd = workflow_dir(root)

    raw_plan = (args.plan or "").strip()
    plan_path = safe_relative_path(root, raw_plan)
    if not plan_path:
        raise WorkflowError(f"Plan file does not exist inside the project: {raw_plan}")

    existing = state_path(root)
    if existing.exists() and not args.force:
        raise WorkflowError(
            f"Workflow state already exists at {STATE_DIR}/{STATE_FILE}. "
            "Use /codex-status first, or rerun adopt with --force if you intentionally want to replace it."
        )

    if args.task_file:
        task = Path(args.task_file).expanduser().read_text(encoding="utf-8").strip()
        task_source = "task_file"
    else:
        task = (args.task or "").strip()
        task_source = "explicit"
    if not task:
        task = f"Execute and complete the adopted ExecPlan at {plan_path}. Treat that ExecPlan as the authoritative task scope."
        task_source = "plan_fallback"

    if args.base_sha:
        base_sha = resolve_commit(root, args.base_sha)
        baseline_source = "explicit"
        baseline_confidence = "explicit"
    else:
        base_sha = resolve_commit(root, "HEAD")
        baseline_source = "current_head_at_adoption"
        baseline_confidence = "assumed"

    task_file = wd / "task.md"
    task_file.write_text(task + "\n", encoding="utf-8")
    adoption = snapshot_adoption(root)

    state: dict[str, Any] = {
        "version": 3,
        "adopted": True,
        "task": task,
        "task_source": task_source,
        "task_file": f"{STATE_DIR}/task.md",
        "plan_path": plan_path,
        "planner_thread_id": None,
        "review_threads": [],
        "model": MODEL,
        "reasoning_effort": REASONING_EFFORT,
        "codex_version": codex_version(root),
        "base_sha": base_sha,
        "baseline_source": baseline_source,
        "baseline_confidence": baseline_confidence,
        "review_round": 0,
        "status": "adopted",
        "created_at": now_iso(),
        "updated_at": now_iso(),
        **adoption,
    }
    save_state(root, state)
    context_path = build_review_context(state, root)
    state["review_context"] = context_path
    save_state(root, state)

    print("PLAN_ADOPTED")
    print(f"PLAN_PATH: {plan_path}")
    print(f"BASE_SHA: {base_sha}")
    print(f"BASELINE_SOURCE: {baseline_source}")
    print(f"BASELINE_CONFIDENCE: {baseline_confidence}")
    print(f"REVIEW_CONTEXT: {context_path}")
    print(f"MODEL: {MODEL}")
    print(f"REASONING_EFFORT: {REASONING_EFFORT}")
    if baseline_confidence == "assumed":
        print(
            "WARNING: BASE_SHA defaulted to current HEAD. If ZCode implementation was already committed before adoption, "
            "rerun adopt with --force --base-sha <commit-before-implementation>."
        )
    return 0


def verdict_from_message(message: str) -> str:
    for line in message.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped == "VERDICT: APPROVED":
            return "approved"
        if stripped == "VERDICT: NEEDS_FIX":
            return "needs_fix"
        break
    return "invalid"


def command_review(args: argparse.Namespace) -> int:
    root = find_project_root(Path(args.project) if args.project else None)
    state = load_state(root)
    plan = root / state["plan_path"]
    if not plan.exists():
        raise WorkflowError(f"Plan file no longer exists: {state['plan_path']}")

    round_no = int(state.get("review_round", 0)) + 1
    context_path = build_review_context(state, root)
    returned_thread_id, final_message = invoke_codex(
        root,
        review_prompt(state, root, context_path),
        sandbox="read-only",
        log_prefix=f"review-{round_no:02d}",
    )

    reviews = workflow_dir(root) / "reviews"
    reviews.mkdir(parents=True, exist_ok=True)
    review_path = reviews / f"round-{round_no:02d}.md"
    review_path.write_text(final_message + "\n", encoding="utf-8")

    verdict = verdict_from_message(final_message)
    if verdict == "invalid":
        state["status"] = "review_invalid"
    else:
        state["status"] = verdict
    state["review_round"] = round_no
    state["last_review"] = review_path.relative_to(root).as_posix()
    state["review_context"] = context_path
    state["last_review_thread_id"] = returned_thread_id
    review_threads = list(state.get("review_threads") or [])
    review_threads.append({
        "round": round_no,
        "thread_id": returned_thread_id,
        "review_path": state["last_review"],
        "verdict": verdict,
        "created_at": now_iso(),
    })
    state["review_threads"] = review_threads
    state["updated_at"] = now_iso()
    save_state(root, state)

    if verdict == "approved":
        print("VERDICT: APPROVED")
        print(f"REVIEW_ROUND: {round_no}")
        print(f"REVIEW_PATH: {state['last_review']}")
        print(f"REVIEW_CONTEXT: {context_path}")
        print(f"REVIEW_THREAD_ID: {returned_thread_id}")
        return 0
    if verdict == "needs_fix":
        print("VERDICT: NEEDS_FIX")
        print(f"REVIEW_ROUND: {round_no}")
        print(f"REVIEW_PATH: {state['last_review']}")
        print(f"REVIEW_CONTEXT: {context_path}")
        print(f"REVIEW_THREAD_ID: {returned_thread_id}")
        return 0

    print("VERDICT: INVALID")
    print(f"REVIEW_ROUND: {round_no}")
    print(f"REVIEW_PATH: {state['last_review']}")
    print(f"REVIEW_CONTEXT: {context_path}")
    print(f"REVIEW_THREAD_ID: {returned_thread_id}")
    print("Codex did not follow the required first-line verdict contract.")
    return 3


def command_status(args: argparse.Namespace) -> int:
    root = find_project_root(Path(args.project) if args.project else None)
    state = load_state(root)
    print(json.dumps(state, indent=2, ensure_ascii=False))
    return 0


ARCHIVE_ITEMS = [
    STATE_FILE,
    "task.md",
    IMPLEMENTATION_REPORT,
    REVIEW_CONTEXT,
    "plan-response.md",
    "baseline",
    "adoption",
    "codex",
    "reviews",
]


def command_complete(args: argparse.Namespace) -> int:
    root = find_project_root(Path(args.project) if args.project else None)
    state = load_state(root)
    wd = workflow_dir(root)

    stamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
    dest = wd / "archive" / stamp
    if dest.exists():
        raise WorkflowError(f"Archive destination already exists: {dest}")
    dest.mkdir(parents=True)

    moved: list[str] = []
    for name in ARCHIVE_ITEMS:
        src = wd / name
        if src.exists():
            shutil.move(str(src), str(dest / name))
            moved.append(name)

    status = str(state.get("status", "unknown"))
    rounds = int(state.get("review_round", 0))
    print("WORKFLOW_ARCHIVED")
    print(f"ARCHIVE_PATH: {dest.relative_to(root).as_posix()}")
    print(f"PLAN_PATH: {state.get('plan_path')}")
    print(f"FINAL_STATUS: {status}")
    print(f"REVIEW_ROUNDS: {rounds}")
    print(f"ARCHIVED_ITEMS: {', '.join(moved)}")
    if status != "approved":
        print(
            "WARNING: workflow was archived without an APPROVED verdict. "
            "Outstanding review gaps remain recorded in the archived reviews."
        )
    return 0


def command_bootstrap(args: argparse.Namespace) -> int:
    root = find_project_root(Path(args.project) if args.project else None)
    ensure_local_git_exclude(root)
    workflow_dir(root)
    print(f"READY: {root}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="codex-workflow",
        description="Bridge ZCode implementation with Codex CLI planning/review.",
    )
    parser.add_argument("--project", help="Project directory; defaults to current Git repository.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_boot = sub.add_parser("bootstrap", help="Initialize local workflow state directory.")
    p_boot.set_defaults(func=command_bootstrap)

    p_plan = sub.add_parser("plan", help="Ask Codex CLI to create an ExecPlan using PLANS.md.")
    group = p_plan.add_mutually_exclusive_group(required=True)
    group.add_argument("--task", help="Task text.")
    group.add_argument("--task-file", help="Read task text from a UTF-8 file.")
    p_plan.add_argument(
        "--force",
        action="store_true",
        help="Replace an existing workflow state intentionally.",
    )
    p_plan.set_defaults(func=command_plan)

    p_adopt = sub.add_parser("adopt", help="Adopt an existing ExecPlan without running a Codex Planner session.")
    p_adopt.add_argument("--plan", required=True, help="Existing Plan path inside the project.")
    task_group = p_adopt.add_mutually_exclusive_group()
    task_group.add_argument("--task", help="Original task text; recommended when known.")
    task_group.add_argument("--task-file", help="Read original task text from a UTF-8 file.")
    p_adopt.add_argument(
        "--base-sha",
        help="Commit before implementation started. Defaults to current HEAD and is marked as assumed.",
    )
    p_adopt.add_argument(
        "--force",
        action="store_true",
        help="Replace an existing workflow state intentionally.",
    )
    p_adopt.set_defaults(func=command_adopt)

    p_review = sub.add_parser("review", help="Start a fresh Codex reviewer session for the current implementation.")
    p_review.set_defaults(func=command_review)

    p_complete = sub.add_parser(
        "complete",
        help="Archive the current workflow state and clear the active workflow.",
    )
    p_complete.set_defaults(func=command_complete)

    p_status = sub.add_parser("status", help="Show current workflow state.")
    p_status.set_defaults(func=command_status)
    return parser


def main(argv: Iterable[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        return int(args.func(args))
    except WorkflowError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("ERROR: interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
