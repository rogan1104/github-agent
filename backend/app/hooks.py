"""Git pre-commit hook installer managed by GitHub Agent."""

from __future__ import annotations

import os
import shlex
import stat
from pathlib import Path
from typing import Union

HOOK_MARKER = "# managed-by: github-agent"


def build_pre_commit_script(
    policy_path: str,
    python_executable: str = "python3",
) -> str:
    """Return an executable POSIX shell pre-commit hook script."""
    quoted_py = shlex.quote(python_executable)
    quoted_policy = shlex.quote(policy_path)
    return f"""#!/bin/sh
{HOOK_MARKER}
set -e

STAGED_FILES=$(git diff --cached --name-only --diff-filter=ACMR)
if [ -z "$STAGED_FILES" ]; then
  exit 0
fi

CSV_FILES=$(printf "%s" "$STAGED_FILES" | tr '\\n' ',' | sed 's/,$//')
{quoted_py} -m app.cli check --policy {quoted_policy} --files "$CSV_FILES"
"""


def install_pre_commit_hook(
    repo_root: Union[str, Path],
    policy_path: str,
    force: bool = False,
    python_executable: str = "python3",
) -> Path:
    """Install the managed pre-commit hook into ``<repo_root>/.git/hooks/pre-commit``.

    Raises:
        ValueError: If ``.git/hooks`` does not exist or an unmanaged hook exists
            and ``force`` is False.
    """
    root = Path(repo_root)
    hooks_dir = root / ".git" / "hooks"
    if not hooks_dir.is_dir():
        raise ValueError(f"Git hooks directory not found: {hooks_dir}")

    hook_path = hooks_dir / "pre-commit"
    if hook_path.exists():
        existing = hook_path.read_text(encoding="utf-8", errors="replace")
        if HOOK_MARKER not in existing and not force:
            raise ValueError(
                f"Existing unmanaged pre-commit hook found at {hook_path}. "
                "Pass force=True (or --force) to overwrite."
            )

    script = build_pre_commit_script(policy_path, python_executable=python_executable)
    hook_path.write_text(script, encoding="utf-8")
    current_mode = hook_path.stat().st_mode
    os.chmod(hook_path, current_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH | 0o755)
    return hook_path


def uninstall_pre_commit_hook(repo_root: Union[str, Path]) -> bool:
    """Remove the pre-commit hook only if it is managed by GitHub Agent.

    Returns ``True`` if the hook was removed, ``False`` otherwise.
    """
    hook_path = Path(repo_root) / ".git" / "hooks" / "pre-commit"
    if not hook_path.is_file():
        return False
    content = hook_path.read_text(encoding="utf-8", errors="replace")
    if HOOK_MARKER not in content:
        return False
    hook_path.unlink()
    return True
