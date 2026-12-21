"""Unit tests for the deterministic secret-leak scanner guardrail."""

from __future__ import annotations

from app.config import AgentPolicy, GuardrailsConfig, ScopeRule
from app.github_app import EvaluationRequest, FileDiff, evaluate_pull_request
from app.guardrails import scan_diff_for_secrets

FAKE_GH = "ghp_" + "a1b2c3d4e5" * 4
FAKE_AWS = "AKIA" + "IOSFODNN7EXAMPLE"
FAKE_GOOGLE = "AIza" + "SyDummyKeyForUnitTestsOnly0123456789"
FAKE_PRIV_KEY = "-----BEGIN RSA PRIVATE KEY-----"


def test_detects_newly_added_secrets_and_masks_preview():
    diff = FileDiff(
        path="config/settings.py",
        before_source="DEBUG = False\n",
        after_source=(
            "DEBUG = False\n"
            f'GH_TOKEN = "{FAKE_GH}"\n'
            f'AWS_KEY = "{FAKE_AWS}"\n'
            f'GOOGLE_KEY = "{FAKE_GOOGLE}"\n'
            f'KEY = "{FAKE_PRIV_KEY}"\n'
        ),
    )
    findings = scan_diff_for_secrets([diff])
    rules = {f.rule for f in findings}
    assert rules == {"github_pat", "aws_access_key", "google_api_key", "private_key_block"}

    for finding in findings:
        assert "****" in finding.masked_preview
        assert FAKE_GH not in finding.masked_preview
        assert FAKE_AWS not in finding.masked_preview
        assert FAKE_GOOGLE not in finding.masked_preview
        assert FAKE_PRIV_KEY not in finding.masked_preview


def test_ignores_unchanged_preexisting_lines():
    source = f'EXISTING = "{FAKE_GH}"\nVAL = 1\n'
    diff = FileDiff(
        path="config/settings.py",
        before_source=source,
        after_source=f'EXISTING = "{FAKE_GH}"\nVAL = 2\n',
    )
    assert scan_diff_for_secrets([diff]) == []


def test_clean_code_returns_zero_findings():
    diff = FileDiff(
        path="app/service.py",
        before_source="def add(a, b):\n    return a + b\n",
        after_source="def add(a, b):\n    return a + b + 0\n",
    )
    assert scan_diff_for_secrets([diff]) == []


def test_merge_gate_blocks_pr_with_secret_detected():
    policy = AgentPolicy(
        version="1.0",
        no_fly_zones=["auth/**"],
        allowed_scopes=[ScopeRule(name="app", allowed_paths=["app/**"])],
        guardrails=GuardrailsConfig(require_approval_receipt=False),
    )
    decision = evaluate_pull_request(
        EvaluationRequest(
            changed_files=["app/client.py"],
            active_scope_name="app",
            file_diffs=[
                FileDiff(
                    path="app/client.py",
                    before_source="TOKEN = ''\n",
                    after_source=f'TOKEN = "{FAKE_GH}"\n',
                )
            ],
        ),
        policy,
    )
    assert decision.conclusion == "failure"
    assert decision.receipt.overall_status == "BLOCKED"
    assert any(v.kind == "secret_detected" for v in decision.receipt.violations)
    assert FAKE_GH not in decision.markdown_summary
    assert "ghp_****" in decision.markdown_summary
