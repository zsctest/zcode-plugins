import contextlib
import importlib.util
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "codex_workflow.py"
spec = importlib.util.spec_from_file_location("codex_workflow", SCRIPT)
mod = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(mod)


class WorkflowTests(unittest.TestCase):
    def test_parse_jsonl(self):
        data = "\n".join(
            [
                json.dumps({"type": "thread.started", "thread_id": "thr-1"}),
                json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "first"}}),
                json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "second"}}),
            ]
        )
        thread, messages = mod.parse_jsonl_events(data)
        self.assertEqual(thread, "thr-1")
        self.assertEqual(messages, ["first", "second"])

    def test_verdict(self):
        self.assertEqual(mod.verdict_from_message("VERDICT: APPROVED\nok"), "approved")
        self.assertEqual(mod.verdict_from_message("\nVERDICT: NEEDS_FIX\n- x"), "needs_fix")
        self.assertEqual(mod.verdict_from_message("Summary first\nVERDICT: APPROVED"), "invalid")

    def test_extract_plan_path(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            plan = root / "docs" / "plans" / "x.md"
            plan.parent.mkdir(parents=True)
            plan.write_text("# Plan\n", encoding="utf-8")
            got = mod.extract_plan_path(root, "done\nPLAN_PATH: docs/plans/x.md")
            self.assertEqual(got, "docs/plans/x.md")

    def test_planning_prompt_preserves_plans_contract(self):
        prompt = mod.planning_prompt("implement x")
        self.assertIn("PLANS.md", prompt)
        self.assertIn("PLANNING ONLY", prompt)
        self.assertIn("PLAN_PATH:", prompt)

    def test_fixed_model_and_effort(self):
        self.assertEqual(mod.MODEL, "gpt-5.6-sol")
        self.assertEqual(mod.REASONING_EFFORT, "medium")

    def _make_repo(self, root: Path) -> str:
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
        (root / "PLANS.md").write_text("# Plans\n", encoding="utf-8")
        (root / "app.py").write_text("print('old')\n", encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=root, check=True)
        subprocess.run(["git", "commit", "-qm", "base"], cwd=root, check=True)
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, check=True, text=True, stdout=subprocess.PIPE).stdout.strip()

    def test_review_context_is_compact_index(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            base = self._make_repo(root)
            wd = root / mod.STATE_DIR
            (wd / "baseline").mkdir(parents=True)
            (wd / "baseline" / "initial.status").write_text("", encoding="utf-8")
            (wd / "baseline" / "initial.diff").write_text("", encoding="utf-8")
            (wd / "baseline" / "initial.untracked.json").write_text("[]\n", encoding="utf-8")
            (wd / mod.IMPLEMENTATION_REPORT).write_text("Tests: pytest -q => 10 passed\n", encoding="utf-8")
            plan = root / "docs" / "plans" / "x.md"
            plan.parent.mkdir(parents=True)
            plan.write_text("# Plan\n", encoding="utf-8")
            (root / "app.py").write_text("print('new')\n", encoding="utf-8")
            state = {
                "task": "change app",
                "plan_path": "docs/plans/x.md",
                "planner_thread_id": "planner-1",
                "base_sha": base,
                "baseline_status": f"{mod.STATE_DIR}/baseline/initial.status",
                "baseline_diff": f"{mod.STATE_DIR}/baseline/initial.diff",
                "baseline_untracked": f"{mod.STATE_DIR}/baseline/initial.untracked.json",
                "dirty_at_start": False,
                "model": mod.MODEL,
                "reasoning_effort": mod.REASONING_EFFORT,
            }
            rel = mod.build_review_context(state, root)
            text = (root / rel).read_text(encoding="utf-8")
            self.assertIn("# Review Context", text)
            self.assertIn("app.py", text)
            self.assertIn("10 passed", text)
            self.assertNotIn("print('new')", text)  # no raw diff/source stuffed into context
            self.assertNotIn("planner-1", text)  # audit-only thread id stays out of reviewer context

    def test_review_starts_fresh_session_and_records_thread(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            base = self._make_repo(root)
            wd = root / mod.STATE_DIR
            (wd / "baseline").mkdir(parents=True)
            for name, content in [("initial.status", ""), ("initial.diff", ""), ("initial.untracked.json", "[]\n")]:
                (wd / "baseline" / name).write_text(content, encoding="utf-8")
            plan = root / "plan.md"
            plan.write_text("# Plan\n", encoding="utf-8")
            state = {
                "version": 2,
                "task": "x",
                "plan_path": "plan.md",
                "planner_thread_id": "planner-thread",
                "review_threads": [],
                "base_sha": base,
                "baseline_status": f"{mod.STATE_DIR}/baseline/initial.status",
                "baseline_diff": f"{mod.STATE_DIR}/baseline/initial.diff",
                "baseline_untracked": f"{mod.STATE_DIR}/baseline/initial.untracked.json",
                "dirty_at_start": False,
                "model": mod.MODEL,
                "reasoning_effort": mod.REASONING_EFFORT,
                "review_round": 0,
                "status": "planned",
            }
            mod.save_state(root, state)
            args = type("Args", (), {"project": str(root)})()
            calls = {}

            def fake_invoke(root_arg, prompt, **kwargs):
                calls.update(kwargs)
                self.assertIn("fresh, independent", prompt)
                self.assertIn("review-context.md", prompt)
                return "reviewer-fresh-1", "VERDICT: APPROVED\nLooks good."

            with mock.patch.object(mod, "invoke_codex", side_effect=fake_invoke):
                rc = mod.command_review(args)
            self.assertEqual(rc, 0)
            self.assertNotIn("resume_thread_id", calls)
            saved = mod.load_state(root)
            self.assertEqual(saved["planner_thread_id"], "planner-thread")
            self.assertEqual(saved["last_review_thread_id"], "reviewer-fresh-1")
            self.assertEqual(saved["review_threads"][0]["thread_id"], "reviewer-fresh-1")
            self.assertEqual(saved["review_threads"][0]["round"], 1)

    def test_v01_state_migrates_planner_thread_for_audit(self):
        state = {"version": 1, "codex_thread_id": "old-planner"}
        got = mod.normalize_state(state)
        self.assertEqual(got["version"], 3)
        self.assertEqual(got["planner_thread_id"], "old-planner")
        self.assertEqual(got["review_threads"], [])

    def test_adopt_existing_plan_defaults_to_head_and_marks_assumed(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            base = self._make_repo(root)
            plan = root / "docs" / "plans" / "existing.md"
            plan.parent.mkdir(parents=True, exist_ok=True)
            plan.write_text("# Existing Plan\n", encoding="utf-8")
            (root / "app.py").write_text("print('midstream')\n", encoding="utf-8")
            args = type(
                "Args",
                (),
                {
                    "project": str(root),
                    "plan": "docs/plans/existing.md",
                    "task": "existing task",
                    "task_file": None,
                    "base_sha": None,
                    "force": False,
                },
            )()
            with mock.patch.object(mod, "codex_version", return_value="codex-test"):
                rc = mod.command_adopt(args)
            self.assertEqual(rc, 0)
            saved = mod.load_state(root)
            self.assertTrue(saved["adopted"])
            self.assertIsNone(saved["planner_thread_id"])
            self.assertEqual(saved["base_sha"], base)
            self.assertEqual(saved["baseline_source"], "current_head_at_adoption")
            self.assertEqual(saved["baseline_confidence"], "assumed")
            self.assertEqual(saved["status"], "adopted")
            self.assertTrue((root / saved["review_context"]).exists())
            context = (root / saved["review_context"]).read_text(encoding="utf-8")
            self.assertIn("adopted after implementation had already started", context)
            self.assertIn("app.py", context)

    def test_adopt_accepts_historical_base_sha(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            base = self._make_repo(root)
            (root / "app.py").write_text("print('commit-one')\n", encoding="utf-8")
            subprocess.run(["git", "add", "app.py"], cwd=root, check=True)
            subprocess.run(["git", "commit", "-qm", "implementation one"], cwd=root, check=True)
            plan = root / "plan.md"
            plan.write_text("# Plan\n", encoding="utf-8")
            args = type(
                "Args",
                (),
                {
                    "project": str(root),
                    "plan": "plan.md",
                    "task": "historical baseline",
                    "task_file": None,
                    "base_sha": base[:12],
                    "force": False,
                },
            )()
            with mock.patch.object(mod, "codex_version", return_value="codex-test"):
                rc = mod.command_adopt(args)
            self.assertEqual(rc, 0)
            saved = mod.load_state(root)
            self.assertEqual(saved["base_sha"], base)
            self.assertEqual(saved["baseline_source"], "explicit")
            self.assertEqual(saved["baseline_confidence"], "explicit")
            self.assertIn("app.py", mod.current_changed_paths(root, saved))

    def test_adopt_refuses_to_replace_existing_state_without_force(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._make_repo(root)
            plan = root / "plan.md"
            plan.write_text("# Plan\n", encoding="utf-8")
            mod.save_state(root, {"version": 3, "task": "old"})
            args = type(
                "Args",
                (),
                {
                    "project": str(root),
                    "plan": "plan.md",
                    "task": "new",
                    "task_file": None,
                    "base_sha": None,
                    "force": False,
                },
            )()
            with self.assertRaises(mod.WorkflowError):
                mod.command_adopt(args)

    def test_plan_refuses_to_replace_existing_state_without_force(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._make_repo(root)
            plan = root / "plan.md"
            plan.write_text("# Plan\n", encoding="utf-8")
            mod.save_state(root, {"version": 3, "task": "old", "plan_path": "plan.md"})
            args = type(
                "Args",
                (),
                {"project": str(root), "task": "new", "task_file": None, "force": False},
            )()
            with mock.patch.object(mod, "invoke_codex") as fake_invoke:
                with self.assertRaises(mod.WorkflowError):
                    mod.command_plan(args)
            fake_invoke.assert_not_called()  # refusal must cost no Codex session
            saved = mod.load_state(root)
            self.assertEqual(saved["task"], "old")  # existing state untouched

    def test_plan_force_replaces_existing_state(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._make_repo(root)
            plan = root / "plan.md"
            plan.write_text("# Plan\n", encoding="utf-8")
            mod.save_state(root, {"version": 3, "task": "old", "plan_path": "plan.md"})
            args = type(
                "Args",
                (),
                {"project": str(root), "task": "new", "task_file": None, "force": True},
            )()
            with mock.patch.object(
                mod, "invoke_codex", return_value=("planner-2", "PLAN_PATH: plan.md")
            ), mock.patch.object(mod, "codex_version", return_value="codex-test"):
                rc = mod.command_plan(args)
            self.assertEqual(rc, 0)
            saved = mod.load_state(root)
            self.assertEqual(saved["task"], "new")
            self.assertEqual(saved["planner_thread_id"], "planner-2")
            self.assertEqual(saved["review_round"], 0)

    def test_complete_archives_active_workflow_and_clears_state(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._make_repo(root)
            wd = root / mod.STATE_DIR
            plan = root / "plan.md"
            plan.write_text("# Plan\n", encoding="utf-8")
            mod.save_state(
                root,
                {
                    "version": 3,
                    "task": "x",
                    "plan_path": "plan.md",
                    "review_round": 2,
                    "status": "needs_fix",
                },
            )
            (wd / "reviews").mkdir(parents=True)
            (wd / "reviews" / "round-01.md").write_text("VERDICT: NEEDS_FIX\n", encoding="utf-8")
            (wd / "zcode-implementation.md").write_text("done\n", encoding="utf-8")
            (wd / "bin").mkdir()
            (wd / "bin" / "codex-workflow").write_text("#!/bin/sh\n", encoding="utf-8")
            args = type("Args", (), {"project": str(root)})()

            captured = io.StringIO()
            with contextlib.redirect_stdout(captured):
                rc = mod.command_complete(args)
            self.assertEqual(rc, 0)
            out = captured.getvalue()
            self.assertIn("WORKFLOW_ARCHIVED", out)
            self.assertIn("FINAL_STATUS: needs_fix", out)
            self.assertIn("REVIEW_ROUNDS: 2", out)
            self.assertIn("WARNING", out)  # archived without APPROVED verdict

            self.assertFalse((wd / mod.STATE_FILE).exists())
            self.assertFalse((wd / "reviews").exists())
            self.assertFalse((wd / "zcode-implementation.md").exists())
            self.assertTrue((wd / "bin" / "codex-workflow").exists())  # launcher kept

            archives = sorted((wd / "archive").iterdir())
            self.assertEqual(len(archives), 1)
            arc = archives[0]
            self.assertTrue((arc / mod.STATE_FILE).exists())
            self.assertTrue((arc / "reviews" / "round-01.md").exists())
            self.assertTrue((arc / "zcode-implementation.md").exists())

            with self.assertRaises(mod.WorkflowError):
                mod.load_state(root)  # no active workflow remains


if __name__ == "__main__":
    unittest.main()
