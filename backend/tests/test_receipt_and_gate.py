"""Unit tests for PR verification receipt, webhooks, merge gate, and API."""

from __future__ import annotations

import hashlib
import hmac
import importlib.util
import json

import pytest

from app.config import AgentPolicy, ScopeRule
from app.github_app import (
    EvaluationRequest,
    FileDiff,
    evaluate_pull_request,
    parse_webhook_event,
    verify_github_signature,
)
from app.guardrails import (
    PRVerificationReceipt,
    PolicyViolation,
    Severity,
    render_receipt_markdown,
)


def _sign(body: bytes, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def _sample_policy() -> AgentPolicy:
    return AgentPolicy(
        version="1.0",
        no_fly_zones=["auth/**", ".env*", "Dockerfile"],
        allowed_scopes=[
            ScopeRule(
                name="footer-only",
                allowed_paths=["ui/**"],
                allowed_symbols=["footer"],
                intent="Modify footer function only",
            ),
            ScopeRule(
                name="billing-tax",
                allowed_paths=["billing/**"],
                allowed_symbols=["compute_tax"],
                intent="Update tax calculation",
            ),
        ],
    )


# ---------------------------------------------------------------------------
# 1. PRVerificationReceipt & Markdown rendering
# ---------------------------------------------------------------------------


def test_render_receipt_markdown_pass_and_blocked():
    pass_receipt = PRVerificationReceipt(
        overall_status="PASS",
        scope_match_pct=100.0,
        checked_files=["ui/layout.py"],
        no_fly_hits=[],
        no_fly_override_used=False,
        ast_drift_count=0,
        caller_impact_files=1,
        caller_impact_summary=["`ui/layout.py::footer` -> `app/page.py` (line 9)"],
        violations=[],
        test_status="PASSED",
        retry_count=0,
        parser_backend="stdlib-ast",
    )
    md_pass = render_receipt_markdown(pass_receipt)
    assert "PASS" in md_pass
    assert "100.0%" in md_pass
    assert "### Caller Impact" in md_pass
    assert "`ui/layout.py::footer`" in md_pass
    assert "No policy or AST scope violations detected." in md_pass

    blocked_receipt = PRVerificationReceipt(
        overall_status="BLOCKED",
        scope_match_pct=50.0,
        checked_files=["auth/login.py", "ui/layout.py"],
        no_fly_hits=["auth/login.py"],
        no_fly_override_used=False,
        ast_drift_count=1,
        violations=[
            PolicyViolation(
                kind="no_fly_zone",
                path="auth/login.py",
                rule="no_fly_zones",
                message="File auth/login.py matches no-fly zone 'auth/**'.",
                severity=Severity.ERROR,
            ),
            PolicyViolation(
                kind="no_fly_zone_override",
                path="Dockerfile",
                rule="no_fly_zones",
                message="Override active for Dockerfile.",
                severity=Severity.WARNING,
            ),
        ],
        test_status="FAILED",
        retry_count=2,
    )
    md_blocked = render_receipt_markdown(blocked_receipt)
    assert "BLOCKED" in md_blocked
    assert "### Blocking Violations" in md_blocked
    assert "no_fly_zone" in md_blocked
    assert "### Warnings" in md_blocked


# ---------------------------------------------------------------------------
# 2. Webhook signature verification & event parsing
# ---------------------------------------------------------------------------


def test_verify_github_signature():
    payload = b'{"action":"opened"}'
    secret = "top-secret-key"
    valid_sig = _sign(payload, secret)

    assert verify_github_signature(payload, valid_sig, secret) is True
    assert verify_github_signature(payload, "sha256=deadbeef", secret) is False
    assert verify_github_signature(payload, None, secret) is False
    assert verify_github_signature(payload, "", secret) is False
    assert verify_github_signature(payload, "sha1=abc", secret) is False
    assert verify_github_signature(payload, valid_sig, "") is False


def test_parse_webhook_event_pull_request():
    payload = {
        "action": "opened",
        "number": 42,
        "repository": {"full_name": "acme/github-agent"},
        "pull_request": {
            "number": 42,
            "head": {"ref": "feat/footer", "sha": "abc123def"},
            "labels": [{"name": "scope:footer-only"}, {"name": "draft"}],
        },
        "sender": {"login": "octocat"},
    }
    event = parse_webhook_event("pull_request", payload)
    assert event is not None
    assert event.event_type == "pull_request"
    assert event.action == "opened"
    assert event.repo_full_name == "acme/github-agent"
    assert event.pr_number == 42
    assert event.branch == "feat/footer"
    assert event.head_sha == "abc123def"
    assert event.labels == ["scope:footer-only", "draft"]
    assert event.sender == "octocat"

    # Unhandled PR action returns None
    ignored = parse_webhook_event("pull_request", {**payload, "action": "closed"})
    assert ignored is None


def test_parse_webhook_event_issue_comment_agent_command():
    payload = {
        "action": "created",
        "repository": {"full_name": "acme/github-agent"},
        "issue": {"number": 7, "labels": [{"name": "migration"}]},
        "comment": {
            "body": "Looks good, please run @agent add-tests billing/tax.py",
            "user": {"login": "reviewer"},
        },
    }
    event = parse_webhook_event("issue_comment", payload)
    assert event is not None
    assert event.event_type == "issue_comment"
    assert event.pr_number == 7
    assert event.command == "add-tests"
    assert event.command_args == "billing/tax.py"
    assert event.sender == "reviewer"

    # Comment without @agent command still parses cleanly with command=None
    plain = parse_webhook_event(
        "issue_comment",
        {**payload, "comment": {"body": "LGTM!", "user": {"login": "reviewer"}}},
    )
    assert plain is not None
    assert plain.command is None

    # Unsupported event returns None
    assert parse_webhook_event("star", payload) is None


# ---------------------------------------------------------------------------
# 3. End-to-end Merge Gate evaluation
# ---------------------------------------------------------------------------


def test_evaluate_pull_request_pass_with_caller_impact():
    policy = _sample_policy()
    request = EvaluationRequest(
        changed_files=["billing/tax.py"],
        active_scope_name="billing-tax",
        has_no_fly_override=False,
        file_diffs=[
            FileDiff(
                path="billing/tax.py",
                before_source="def compute_tax(x):\n    return x * 0.1\n",
                after_source="def compute_tax(x):\n    return x * 0.12\n",
            )
        ],
        repo_files={
            "billing/tax.py": "def compute_tax(x):\n    return x * 0.12\n",
            "api/orders.py": "from billing.tax import compute_tax\n\ndef total(x):\n    return compute_tax(x)\n",
        },
        test_status="PASSED",
        retry_count=1,
    )
    decision = evaluate_pull_request(request, policy)
    assert decision.conclusion == "success"
    assert decision.receipt.overall_status == "PASS"
    assert decision.receipt.scope_match_pct == 100.0
    assert decision.receipt.ast_drift_count == 0
    assert decision.receipt.caller_impact_files == 1
    assert any("api/orders.py" in s for s in decision.receipt.caller_impact_summary)
    assert "PASS" in decision.markdown_summary


def test_evaluate_pull_request_blocked_by_ast_drift_and_no_fly_zone():
    policy = _sample_policy()
    request = EvaluationRequest(
        changed_files=["ui/layout.py", "auth/login.py"],
        active_scope_name="footer-only",
        has_no_fly_override=False,
        file_diffs=[
            FileDiff(
                path="ui/layout.py",
                before_source="def header():\n    return 'a'\n\ndef footer():\n    return 'b'\n",
                after_source="def header():\n    return 'CHANGED'\n\ndef footer():\n    return 'b2'\n",
            )
        ],
    )
    decision = evaluate_pull_request(request, policy)
    assert decision.conclusion == "failure"
    assert decision.receipt.overall_status == "BLOCKED"
    assert decision.receipt.ast_drift_count == 1
    assert "auth/login.py" in decision.receipt.no_fly_hits
    assert decision.receipt.scope_match_pct == 50.0
    assert "BLOCKED" in decision.markdown_summary


def test_evaluate_pull_request_blocked_by_syntax_error():
    policy = _sample_policy()
    request = EvaluationRequest(
        changed_files=["ui/layout.py"],
        active_scope_name="footer-only",
        file_diffs=[
            FileDiff(
                path="ui/layout.py",
                before_source="def footer():\n    return 'ok'\n",
                after_source="def footer(:\n    return 'broken'\n",
            )
        ],
    )
    decision = evaluate_pull_request(request, policy)
    assert decision.conclusion == "failure"
    assert any(v.kind == "syntax_error" for v in decision.receipt.violations)


def test_evaluate_pull_request_override_warning_allows_pass():
    policy = _sample_policy()
    request = EvaluationRequest(
        changed_files=["Dockerfile"],
        active_scope_name=None,
        has_no_fly_override=True,
    )
    decision = evaluate_pull_request(request, policy)
    assert decision.conclusion == "success"
    assert decision.receipt.overall_status == "PASS"
    assert decision.receipt.no_fly_override_used is True
    assert decision.receipt.no_fly_hits == ["Dockerfile"]


def test_evaluate_pull_request_unknown_scope_raises():
    policy = _sample_policy()
    request = EvaluationRequest(
        changed_files=["ui/layout.py"],
        active_scope_name="does-not-exist",
    )
    with pytest.raises(ValueError):
        evaluate_pull_request(request, policy)


# ---------------------------------------------------------------------------
# 4. FastAPI endpoint tests (skipped cleanly when fastapi is not installed)
# ---------------------------------------------------------------------------


@pytest.mark.skipif(
    importlib.util.find_spec("fastapi") is None,
    reason="fastapi is not installed in this environment",
)
def test_fastapi_endpoints(monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app

    client = TestClient(app)

    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}

    eval_resp = client.post(
        "/guardrails/evaluate",
        json={
            "changed_files": ["examples/footer.tsx"],
            "active_scope_name": "footer-only",
        },
    )
    assert eval_resp.status_code == 200
    assert eval_resp.json()["conclusion"] == "success"

    secret = "hook-secret"
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", secret)
    body = json.dumps(
        {
            "action": "opened",
            "number": 12,
            "repository": {"full_name": "acme/repo"},
            "pull_request": {"head": {"ref": "feat/x", "sha": "1234"}},
            "sender": {"login": "dev"},
        }
    ).encode("utf-8")

    bad_resp = client.post(
        "/webhooks/github",
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Event": "pull_request",
            "X-Hub-Signature-256": "sha256=bad",
        },
    )
    assert bad_resp.status_code == 401

    ok_resp = client.post(
        "/webhooks/github",
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Event": "pull_request",
            "X-Hub-Signature-256": _sign(body, secret),
        },
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["status"] == "accepted"
    assert ok_resp.json()["event"]["pr_number"] == 12


@pytest.mark.skipif(
    importlib.util.find_spec("fastapi") is None,
    reason="fastapi is not installed in this environment",
)
def test_guardrails_evaluate_respects_agent_policy_path(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from app.main import app

    def write_policy(name: str, allowed_path: str) -> str:
        path = tmp_path / name
        path.write_text(
            'version: "1.0"\n'
            "allowed_scopes:\n"
            '  - name: "custom-scope"\n'
            f'    allowed_paths: ["{allowed_path}"]\n',
            encoding="utf-8",
        )
        return str(path)

    # "custom-scope" does not exist in the default policy, so these requests
    # only succeed when the intended policy file is loaded.
    monkeypatch.setenv("AGENT_POLICY_PATH", write_policy("env.yml", "env_only/**"))
    explicit_path = write_policy("explicit.yml", "explicit_only/**")
    client = TestClient(app)
    payload = {"changed_files": ["env_only/a.py"], "active_scope_name": "custom-scope"}

    env_resp = client.post("/guardrails/evaluate", json=payload)
    assert env_resp.status_code == 200
    assert env_resp.json()["conclusion"] == "success"

    # An explicit policy_path takes precedence over the environment variable.
    explicit_resp = client.post(
        "/guardrails/evaluate", json={**payload, "policy_path": explicit_path}
    )
    assert explicit_resp.status_code == 200
    assert explicit_resp.json()["conclusion"] == "failure"


@pytest.mark.skipif(
    importlib.util.find_spec("fastapi") is None,
    reason="fastapi is not installed in this environment",
)
def test_live_webhook_without_secret_fails_closed(monkeypatch, caplog):
    from fastapi.testclient import TestClient

    from app import main

    def forbidden_client(*args, **kwargs):
        raise AssertionError("GitHub must not be contacted for unauthenticated webhooks")

    monkeypatch.setattr(main, "GitHubClient", forbidden_client)
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    monkeypatch.delenv("GITHUB_WEBHOOK_SECRET", raising=False)

    with TestClient(main.app) as client:  # context manager runs startup
        assert "GITHUB_WEBHOOK_SECRET is not set" in caplog.text
        resp = client.post(
            "/webhooks/github",
            json={
                "action": "opened",
                "number": 12,
                "repository": {"full_name": "acme/repo"},
                "pull_request": {"head": {"ref": "feat/x", "sha": "1234"}},
            },
            headers={"X-GitHub-Event": "pull_request"},
        )
    assert resp.status_code == 503
