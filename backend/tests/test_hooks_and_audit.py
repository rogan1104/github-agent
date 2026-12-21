"""Unit tests for the git pre-commit hook installer and JSONL audit log."""

from __future__ import annotations

import json
import stat

import pytest

from app.audit_log import (
    append_audit_entry,
    read_audit_entries,
    summarize_audit_history,
)
from app.cli import main as cli_main
from app.config import AgentPolicy, GuardrailsConfig, ScopeRule
from app.github_app import EvaluationRequest, evaluate_pull_request
from app.hooks import (
    HOOK_MARKER,
    install_pre_commit_hook,
    uninstall_pre_commit_hook,
)


def _init_fake_git_repo(tmp_path):
    hooks_dir = tmp_path / ".git" / "hooks"
    hooks_dir.mkdir(parents=True)
    return tmp_path, hooks_dir


def _sample_policy() -> AgentPolicy:
    return AgentPolicy(
        version="1.0",
        no_fly_zones=["auth/**"],
        allowed_scopes=[
            ScopeRule(name="footer-only", allowed_paths=["components/footer.py"]),
        ],
        guardrails=GuardrailsConfig(require_approval_receipt=False),
    )


def test_install_and_uninstall_pre_commit_hook(tmp_path):
    repo, hooks_dir = _init_fake_git_repo(tmp_path)
    hook_path = install_pre_commit_hook(repo, "agent-policy.example.yml")
    assert hook_path == hooks_dir / "pre-commit"
    assert hook_path.is_file()
    content = hook_path.read_text(encoding="utf-8")
    assert HOOK_MARKER in content
    assert hook_path.stat().st_mode & stat.S_IXUSR

    assert uninstall_pre_commit_hook(repo) is True
    assert not hook_path.exists()
    assert uninstall_pre_commit_hook(repo) is False


def test_install_refuses_to_overwrite_custom_hook_without_force(tmp_path):
    repo, hooks_dir = _init_fake_git_repo(tmp_path)
    hook_path = hooks_dir / "pre-commit"
    hook_path.write_text("#!/bin/sh\necho custom hook\n", encoding="utf-8")

    with pytest.raises(ValueError, match="unmanaged"):
        install_pre_commit_hook(repo, "agent-policy.example.yml", force=False)

    # Uninstall must leave unmanaged custom hooks untouched.
    assert uninstall_pre_commit_hook(repo) is False
    assert hook_path.is_file()

    # force=True overwrites cleanly.
    install_pre_commit_hook(repo, "agent-policy.example.yml", force=True)
    assert HOOK_MARKER in hook_path.read_text(encoding="utf-8")


def test_audit_log_append_read_and_summarize(tmp_path):
    log_path = tmp_path / ".github-agent" / "audit.jsonl"

    # Missing file returns empty cleanly.
    assert read_audit_entries(log_path) == []
    empty_summary = summarize_audit_history(log_path)
    assert empty_summary.total_runs == 0

    policy = _sample_policy()
    ok = evaluate_pull_request(
        EvaluationRequest(changed_files=["components/footer.py"], active_scope_name="footer-only"),
        policy,
    )
    bad = evaluate_pull_request(
        EvaluationRequest(changed_files=["auth/login.py"], active_scope_name="footer-only"),
        policy,
    )

    append_audit_entry(ok, log_path, scope_name="footer-only", source="cli")
    append_audit_entry(bad, log_path, scope_name="footer-only", source="webhook")

    entries = read_audit_entries(log_path, limit=10)
    assert len(entries) == 2

    summary = summarize_audit_history(log_path, limit=10)
    assert summary.total_runs == 2
    assert summary.pass_count == 1
    assert summary.blocked_count == 1
    assert summary.pass_rate_pct == 50.0
    assert summary.top_violation_kinds["no_fly_zone"] == 1
    assert summary.top_violation_kinds["out_of_scope"] == 1


def test_cli_hook_and_audit_subcommands(tmp_path, capsys):
    repo, _ = _init_fake_git_repo(tmp_path)
    rc_install = cli_main(["install-hook", "--repo", str(repo), "--policy", "agent-policy.yml"])
    assert rc_install == 0
    assert "Installed GitHub Agent pre-commit hook" in capsys.readouterr().out

    rc_uninst = cli_main(["uninstall-hook", "--repo", str(repo)])
    assert rc_uninst == 0
    assert "Removed GitHub Agent managed pre-commit hook" in capsys.readouterr().out

    log_path = tmp_path / "audit.jsonl"
    rc_audit = cli_main(["audit", "--log", str(log_path), "--json"])
    assert rc_audit == 0
    assert json.loads(capsys.readouterr().out)["total_runs"] == 0
