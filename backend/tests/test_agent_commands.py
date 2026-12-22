"""Unit tests for @agent PR comment command execution."""

from __future__ import annotations

import base64
from typing import Optional

import httpx
import pytest

from app.config import AgentPolicy, GuardrailsConfig, MigrationRule, ScopeRule
from app.github_app import (
    GitHubClient,
    ParsedWebhookEvent,
    handle_agent_command,
)


def _policy() -> AgentPolicy:
    return AgentPolicy(
        version="1.0",
        no_fly_zones=["auth/**"],
        allowed_scopes=[ScopeRule(name="app", allowed_paths=["billing.py"])],
        migration_rules=[
            MigrationRule(
                name="billing_v2",
                source_pattern="billing.py",
                target_pattern="billing.py",
                file_globs=["billing.py"],
            )
        ],
        guardrails=GuardrailsConfig(require_approval_receipt=False),
    )


def _make_event(command: str) -> ParsedWebhookEvent:
    return ParsedWebhookEvent(
        event_type="issue_comment",
        action="created",
        repo_full_name="acme/repo",
        pr_number=7,
        command=command,
        sender="dev",
    )


PR_HEAD_SHA = "c0ffee" * 6 + "abcd"


def _mock_github_client(posted_comments: list, content_refs: Optional[list] = None):
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/contents/" in url and content_refs is not None:
            content_refs.append(request.url.params["ref"])
        if request.method == "GET" and url.endswith("/pulls/7"):
            return httpx.Response(
                200, json={"number": 7, "head": {"ref": "feat/x", "sha": PR_HEAD_SHA}}
            )
        if request.method == "GET" and url.endswith("/pulls/7/files"):
            return httpx.Response(
                200,
                json=[
                    {"filename": "billing.py", "status": "modified"},
                    {"filename": "auth/login.py", "status": "added"},
                    # Its contents are a 404 at the PR head, like on GitHub.
                    {"filename": "auth/removed.py", "status": "removed"},
                ],
            )
        if request.method == "GET" and "/contents/billing.py" in url:
            src = "def calc(x):\n    return x * 2\n\ndef unused():\n    return 1\n"
            return httpx.Response(
                200,
                json={"encoding": "base64", "content": base64.b64encode(src.encode()).decode()},
            )
        if request.method == "GET" and "/contents/auth/login.py" in url:
            src = "def login(expr):\n    return eval(expr)\n"
            return httpx.Response(
                200,
                json={"encoding": "base64", "content": base64.b64encode(src.encode()).decode()},
            )
        if request.method == "POST" and url.endswith("/issues/7/comments"):
            posted_comments.append(request.content.decode("utf-8"))
            return httpx.Response(201, json={"id": 1})
        return httpx.Response(404)

    return GitHubClient(token="tok", client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_agent_help_and_unknown_command():
    comments = []
    gh = _mock_github_client(comments)

    res_help = handle_agent_command(_make_event("help"), _policy(), github_client=gh)
    assert res_help["status"] == "ok"
    assert "@agent check" in res_help["markdown"]

    res_unknown = handle_agent_command(_make_event("dance"), _policy(), github_client=gh)
    assert res_unknown["status"] == "unknown_command"
    assert "Unknown command" in res_unknown["markdown"]
    assert len(comments) == 2


def test_agent_check_command_posts_receipt():
    comments = []
    gh = _mock_github_client(comments)

    res = handle_agent_command(_make_event("check"), _policy(), github_client=gh)
    assert res["status"] == "failure"  # auth/login.py hits no-fly zone
    assert "PR Verification Receipt" in res["markdown"]
    assert "auth/removed.py" in res["markdown"]  # deletions are still policed
    assert len(comments) == 1


def test_agent_dry_run_command_reports_tiers():
    comments = []
    gh = _mock_github_client(comments)

    res = handle_agent_command(_make_event("dry-run"), _policy(), github_client=gh)
    assert res["status"] == "ok"
    assert "SAFE_AUTO_MIGRATE" in res["markdown"]
    assert "DYNAMIC_RISKY" in res["markdown"]
    assert len(comments) == 1


def test_agent_backfill_command_discovers_untested_symbols():
    comments = []
    gh = _mock_github_client(comments)

    res = handle_agent_command(_make_event("backfill"), _policy(), github_client=gh)
    assert res["status"] == "ok"
    assert "unused" in res["markdown"]
    assert "test_unused_backfill" in res["markdown"]
    assert len(comments) == 1


@pytest.mark.parametrize("command", ["dry-run", "backfill"])
@pytest.mark.parametrize("event_sha", [None, "event-sha"])
def test_agent_commands_read_files_at_pr_head(command, event_sha):
    refs: list = []
    gh = _mock_github_client([], content_refs=refs)
    event = _make_event(command).model_copy(update={"head_sha": event_sha})

    res = handle_agent_command(event, _policy(), github_client=gh)

    assert res["status"] == "ok"
    assert refs == [event_sha or PR_HEAD_SHA] * 2
    assert "auth/removed.py" not in res["markdown"]
