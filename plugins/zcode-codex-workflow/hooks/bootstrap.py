#!/usr/bin/env python3
"""Create stable project-local launchers for the plugin bridge.

ZCode plugin install paths are versioned/ephemeral. The SessionStart hook knows the
actual plugin root, so it writes tiny launchers under .agent-workflow/bin/.
"""
from __future__ import annotations

import json
import os
import shlex
import stat
import sys
from pathlib import Path


def _project_dir(payload: dict) -> Path:
    candidates = [
        os.environ.get("CLAUDE_PROJECT_DIR"),
        os.environ.get("ZCODE_PROJECT_DIR"),
        payload.get("cwd"),
        payload.get("projectDir"),
        payload.get("project_dir"),
    ]
    for value in candidates:
        if value:
            return Path(value).expanduser().resolve()
    return Path.cwd().resolve()


def _plugin_root() -> Path:
    value = os.environ.get("ZCODE_PLUGIN_ROOT") or os.environ.get("CLAUDE_PLUGIN_ROOT")
    if value:
        return Path(value).expanduser().resolve()
    return Path(__file__).resolve().parents[1]


def _git_root(start: Path) -> Path:
    cur = start
    while True:
        if (cur / ".git").exists():
            return cur
        if cur.parent == cur:
            return start
        cur = cur.parent


def _ensure_git_exclude(root: Path) -> None:
    git_dir = root / ".git"
    if not git_dir.is_dir():
        return
    exclude = git_dir / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    marker = ".agent-workflow/"
    existing = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
    if marker not in existing.splitlines():
        with exclude.open("a", encoding="utf-8") as fh:
            if existing and not existing.endswith("\n"):
                fh.write("\n")
            fh.write("\n# ZCode Codex workflow local state\n.agent-workflow/\n")


def main() -> int:
    raw = sys.stdin.readline().strip()
    try:
        payload = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        payload = {}

    root = _git_root(_project_dir(payload))
    plugin_root = _plugin_root()
    bridge = plugin_root / "scripts" / "codex_workflow.py"
    if not bridge.exists():
        return 0

    bindir = root / ".agent-workflow" / "bin"
    bindir.mkdir(parents=True, exist_ok=True)

    posix_launcher = bindir / "codex-workflow"
    python_exe = Path(sys.executable).resolve()
    posix_launcher.write_text(
        "#!/bin/sh\nexec " + shlex.quote(str(python_exe)) + " " + shlex.quote(str(bridge)) + ' "$@"\n',
        encoding="utf-8",
    )
    posix_launcher.chmod(posix_launcher.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP)

    windows_launcher = bindir / "codex-workflow.cmd"
    windows_launcher.write_text(
        '@echo off\r\n"' + str(python_exe).replace('"', '""') + '" "' + str(bridge).replace('"', '""') + '" %*\r\n',
        encoding="utf-8",
    )

    _ensure_git_exclude(root)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
