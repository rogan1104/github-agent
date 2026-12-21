"""End-to-end guardrail pipeline test: rogue AI edit vs clean approved edit."""

from __future__ import annotations

import hashlib

from app.audit_log import append_audit_entry, summarize_audit_history
from app.config import AgentPolicy, GuardrailsConfig, ScopeRule
from app.github_app import EvaluationRequest, FileDiff, evaluate_pull_request
from app.guardrails import ApprovalReceipt, sign_receipt


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_e2e_rogue_vs_clean_approved_pipeline(tmp_path):
    secret = "e2e-signing-secret"
    audit_log = tmp_path / ".github-agent" / "audit.jsonl"
    intent = "Add newsletter signup and social links"

    policy = AgentPolicy(
        version="1.0",
        no_fly_zones=["auth/**", ".env*"],
        allowed_scopes=[
            ScopeRule(
                name="footer-task",
                allowed_paths=["components/footer.py"],
                allowed_symbols=["render_footer"],
                intent=intent,
            )
        ],
        guardrails=GuardrailsConfig(max_retries=3, require_approval_receipt=True),
    )

    before_footer = "def render_footer():\n    return 'copyright'\n"
    after_footer = (
        "def render_footer():\n"
        "    return 'newsletter signup and social links'\n"
    )
    approved_receipt = sign_receipt(
        ApprovalReceipt(
            version="1.0",
            task_name="footer-task",
            intent=intent,
            scope_name="footer-task",
            approved_files={"components/footer.py": _sha256(after_footer)},
            approved_at="2026-12-22T00:00:00Z",
            author="rohan",
        ),
        secret,
    )

    # Scenario A: AI goes rogue (edits footer + auth No-Fly Zone + header out-of-scope)
    rogue_decision = evaluate_pull_request(
        EvaluationRequest(
            changed_files=[
                "components/footer.py",
                "auth/login.py",
                "components/header.py",
            ],
            active_scope_name="footer-task",
            intent=intent,
            file_diffs=[
                FileDiff(
                    path="components/footer.py",
                    before_source=before_footer,
                    after_source=after_footer,
                )
            ],
            approval_receipt=approved_receipt,
            current_file_hashes={
                "components/footer.py": _sha256(after_footer),
                "auth/login.py": _sha256("rogue auth edit"),
                "components/header.py": _sha256("rogue header edit"),
            },
            receipt_secret=secret,
        ),
        policy,
    )
    assert rogue_decision.conclusion == "failure"
    assert rogue_decision.receipt.overall_status == "BLOCKED"
    kinds = {v.kind for v in rogue_decision.receipt.violations}
    assert "no_fly_zone" in kinds
    assert "out_of_scope" in kinds
    assert "unapproved_file" in kinds
    append_audit_entry(rogue_decision, audit_log, scope_name="footer-task", intent=intent, source="workflow")

    # Scenario B: Clean approved change inside components/footer.py only
    clean_decision = evaluate_pull_request(
        EvaluationRequest(
            changed_files=["components/footer.py"],
            active_scope_name="footer-task",
            intent=intent,
            file_diffs=[
                FileDiff(
                    path="components/footer.py",
                    before_source=before_footer,
                    after_source=after_footer,
                )
            ],
            approval_receipt=approved_receipt,
            current_file_hashes={"components/footer.py": _sha256(after_footer)},
            receipt_secret=secret,
            test_status="PASSED",
        ),
        policy,
    )
    assert clean_decision.conclusion == "success"
    assert clean_decision.receipt.overall_status == "PASS"
    assert clean_decision.receipt.scope_match_pct == 100.0
    assert clean_decision.receipt.ast_drift_count == 0
    assert clean_decision.receipt.intent_alignment_score is not None
    append_audit_entry(clean_decision, audit_log, scope_name="footer-task", intent=intent, source="workflow")

    # Verify audit history summary
    summary = summarize_audit_history(audit_log)
    assert summary.total_runs == 2
    assert summary.pass_count == 1
    assert summary.blocked_count == 1
    assert summary.pass_rate_pct == 50.0
