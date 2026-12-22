"""Deterministic handlers for ``@agent`` PR comment commands."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from ..config import AgentPolicy
from ..graph.dry_run import run_migration_dry_run
from ..graph.test_backfill import build_backfill_test_stub, find_untested_symbols
from .client import GitHubClient
from .merge_gate import EvaluationRequest, evaluate_pull_request
from .webhooks import ParsedWebhookEvent

HELP_MARKDOWN = """### GitHub Agent — Supported PR Commands

| Command | Description |
| --- | --- |
| `@agent check` | Evaluate changed PR files against policy and post the PR Verification Receipt. |
| `@agent dry-run` | Run read-only migration risk tiering (`SAFE_AUTO_MIGRATE` / `NEEDS_HUMAN_REVIEW` / `DYNAMIC_RISKY`). |
| `@agent backfill` | Discover untested Python symbols in PR files and preview Pytest backfill stubs. |
| `@agent help` | Show this help message. |
"""


def _fetch_pr_python_files(
    gh: GitHubClient,
    repo: str,
    pr_number: int,
    ref: Optional[str],
) -> Dict[str, str]:
    """Fetch the PR's Python files at *ref*, or at the PR's head commit if unset."""
    if not ref:
        # The SHA (unlike the branch name) also resolves for PRs from forks.
        ref = str(gh.get_pull_request(repo, pr_number)["head"]["sha"])
    changed = gh.get_pr_files(repo, pr_number, include_removed=False)
    py_files: Dict[str, str] = {}
    for file_path in changed:
        if file_path.endswith(".py"):
            py_files[file_path] = gh.get_file_content(repo, file_path, ref=ref)
    return py_files


def handle_agent_command(
    event: ParsedWebhookEvent,
    policy: AgentPolicy,
    github_client: Optional[GitHubClient] = None,
    ref: Optional[str] = None,
) -> Dict[str, Any]:
    """Execute a parsed ``@agent <command>`` PR comment event deterministically.

    When *github_client* is provided (and ``repo_full_name`` + ``pr_number`` are
    set), the response Markdown is also posted back as a PR comment. File
    contents are read at *ref*, else ``event.head_sha``, else the PR's head SHA.
    """
    cmd = (event.command or "help").strip().lower()
    repo = event.repo_full_name
    pr_number = event.pr_number
    content_ref = ref or event.head_sha

    if cmd == "help":
        markdown = HELP_MARKDOWN
        status = "ok"
    elif cmd == "check":
        if github_client is None or not repo or pr_number is None:
            return {
                "status": "dry_run",
                "command": cmd,
                "markdown": "GitHub client not configured; skipping live `@agent check`.",
            }
        changed_files = github_client.get_pr_files(repo, pr_number)
        has_override = policy.guardrails.allow_no_fly_override_label in event.labels
        decision = evaluate_pull_request(
            EvaluationRequest(
                changed_files=changed_files,
                has_no_fly_override=has_override,
            ),
            policy,
        )
        markdown = decision.markdown_summary
        status = decision.conclusion
    elif cmd == "dry-run":
        if github_client is None or not repo or pr_number is None:
            return {
                "status": "dry_run",
                "command": cmd,
                "markdown": "GitHub client not configured; skipping live `@agent dry-run`.",
            }
        py_files = _fetch_pr_python_files(github_client, repo, pr_number, ref=content_ref)
        report = run_migration_dry_run(py_files, policy)
        lines: List[str] = [
            "### GitHub Agent — Migration Dry-Run Risk Report",
            "",
            f"- **Total Python files:** {report.total_files}",
            f"- **Safe:** {report.safe_count} | **Review:** {report.review_count} | **Risky:** {report.risky_count}",
            "",
            "| File | Risk Tier | Reasons |",
            "| --- | --- | --- |",
        ]
        for item in report.assessments:
            reason_str = "; ".join(item.reasons) or "—"
            lines.append(f"| `{item.path}` | `{item.tier.value}` | {reason_str} |")
        markdown = "\n".join(lines)
        status = "ok"
    elif cmd == "backfill":
        if github_client is None or not repo or pr_number is None:
            return {
                "status": "dry_run",
                "command": cmd,
                "markdown": "GitHub client not configured; skipping live `@agent backfill`.",
            }
        py_files = _fetch_pr_python_files(github_client, repo, pr_number, ref=content_ref)
        source_only = {k: v for k, v in py_files.items() if not Path(k).name.startswith("test_")}
        tests_only = {k: v for k, v in py_files.items() if Path(k).name.startswith("test_")}
        untested = find_untested_symbols(source_only, tests_only)
        if not untested:
            markdown = "### GitHub Agent — Test Backfill\n\n_No untested symbols found in PR Python files._"
        else:
            lines = ["### GitHub Agent — Test Backfill Suggestions", ""]
            for path, syms in untested.items():
                mod_name = Path(path).stem
                stub = build_backfill_test_stub(mod_name, syms)
                lines.extend(
                    [
                        f"#### `{path}` ({', '.join(f'`{s}`' for s in syms)})",
                        "```python",
                        stub.strip(),
                        "```",
                        "",
                    ]
                )
            markdown = "\n".join(lines).strip()
        status = "ok"
    else:
        markdown = (
            f"Unknown command: `@agent {cmd}`.\n\n{HELP_MARKDOWN}"
        )
        status = "unknown_command"

    if github_client is not None and repo and pr_number is not None:
        github_client.post_pr_comment(repo, pr_number, markdown)

    return {
        "status": status,
        "command": cmd,
        "markdown": markdown,
    }
