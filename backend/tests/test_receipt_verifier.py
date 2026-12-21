"""Unit tests for signed approval receipts and merge-gate verification."""

from __future__ import annotations

import hashlib

from app.config import AgentPolicy, GuardrailsConfig, ScopeRule
from app.github_app import EvaluationRequest, evaluate_pull_request
from app.guardrails import (
    ApprovalReceipt,
    Severity,
    canonical_receipt_payload,
    sign_receipt,
    verify_approval_receipt,
)


def _sha256(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _make_receipt(hashes: dict) -> ApprovalReceipt:
    return ApprovalReceipt(
        version="1.0",
        task_name="update-footer",
        intent="Adjust footer spacing only",
        scope_name="footer-only",
        approved_files=hashes,
        approved_at="2026-12-22T00:00:00Z",
        author="rohan",
    )


def _policy(require_receipt: bool = True) -> AgentPolicy:
    return AgentPolicy(
        version="1.0",
        no_fly_zones=["auth/**"],
        allowed_scopes=[
            ScopeRule(name="footer-only", allowed_paths=["ui/**"], allowed_symbols=[]),
        ],
        guardrails=GuardrailsConfig(require_approval_receipt=require_receipt),
    )


def test_canonical_receipt_payload_sorted_compact_excludes_signature():
    data = {
        "version": "1.0",
        "signature": "sha256=should-be-excluded",
        "task_name": "t1",
        "approved_files": {"z.py": "222", "a.py": "111"},
        "intent": "fix",
        "scope_name": None,
        "approved_at": "2026-12-22T00:00:00Z",
        "author": "dev",
    }
    payload = canonical_receipt_payload(data).decode("utf-8")
    assert payload == (
        '{"approved_at":"2026-12-22T00:00:00Z",'
        '"approved_files":{"a.py":"111","z.py":"222"},'
        '"author":"dev",'
        '"intent":"fix",'
        '"scope_name":null,'
        '"task_name":"t1",'
        '"version":"1.0"}'
    )


def test_valid_signed_receipt_passes():
    secret = "receipt-secret"
    hashes = {"ui/footer.tsx": _sha256("export const Footer = () => null;")}
    signed = sign_receipt(_make_receipt(hashes), secret)
    assert signed.signature.startswith("sha256=")

    violations = verify_approval_receipt(signed, hashes, secret)
    assert violations == []


def test_path_normalization_matches_windows_and_dot_slash():
    secret = "receipt-secret"
    digest = _sha256("content")
    signed = sign_receipt(_make_receipt({"./ui/footer.tsx": digest}), secret)

    violations = verify_approval_receipt(signed, {r"ui\footer.tsx": digest}, secret)
    assert violations == []


def test_tampered_file_hash_is_blocked():
    secret = "receipt-secret"
    original_hash = _sha256("original")
    tampered_hash = _sha256("modified-after-approval")
    signed = sign_receipt(_make_receipt({"ui/footer.tsx": original_hash}), secret)

    violations = verify_approval_receipt(signed, {"ui/footer.tsx": tampered_hash}, secret)
    assert len(violations) == 1
    assert violations[0].kind == "unapproved_edit"
    assert violations[0].severity == Severity.ERROR
    assert violations[0].path == "ui/footer.tsx"


def test_extra_unapproved_file_is_blocked():
    secret = "receipt-secret"
    footer_hash = _sha256("footer")
    header_hash = _sha256("sneaky-cursor-edit")
    signed = sign_receipt(_make_receipt({"ui/footer.tsx": footer_hash}), secret)

    violations = verify_approval_receipt(
        signed,
        {"ui/footer.tsx": footer_hash, "ui/header.tsx": header_hash},
        secret,
    )
    assert len(violations) == 1
    assert violations[0].kind == "unapproved_file"
    assert violations[0].path == "ui/header.tsx"


def test_bad_signature_is_blocked():
    secret = "receipt-secret"
    hashes = {"ui/footer.tsx": _sha256("footer")}
    signed = sign_receipt(_make_receipt(hashes), secret)
    forged = signed.model_copy(update={"signature": "sha256=" + "0" * 64})

    violations = verify_approval_receipt(forged, hashes, secret)
    assert len(violations) == 1
    assert violations[0].kind == "invalid_approval_signature"

    missing_sig = signed.model_copy(update={"signature": ""})
    violations_missing = verify_approval_receipt(missing_sig, hashes, secret)
    assert len(violations_missing) == 1
    assert violations_missing[0].kind == "invalid_approval_signature"


def test_merge_gate_enforces_approval_receipt():
    secret = "gate-secret"
    footer_hash = _sha256("footer-v2")
    signed = sign_receipt(_make_receipt({"ui/footer.tsx": footer_hash}), secret)

    # PASS case
    ok_decision = evaluate_pull_request(
        EvaluationRequest(
            changed_files=["ui/footer.tsx"],
            active_scope_name="footer-only",
            approval_receipt=signed,
            current_file_hashes={"ui/footer.tsx": footer_hash},
            receipt_secret=secret,
        ),
        _policy(require_receipt=True),
    )
    assert ok_decision.conclusion == "success"
    assert ok_decision.receipt.overall_status == "PASS"

    # BLOCKED: missing receipt when policy requires it and secret is configured
    missing_decision = evaluate_pull_request(
        EvaluationRequest(
            changed_files=["ui/footer.tsx"],
            active_scope_name="footer-only",
            approval_receipt=None,
            current_file_hashes={"ui/footer.tsx": footer_hash},
            receipt_secret=secret,
        ),
        _policy(require_receipt=True),
    )
    assert missing_decision.conclusion == "failure"
    assert any(v.kind == "missing_approval_receipt" for v in missing_decision.receipt.violations)
    assert "missing_approval_receipt" in missing_decision.markdown_summary

    # BLOCKED: unapproved edit detected via merge gate
    tampered_decision = evaluate_pull_request(
        EvaluationRequest(
            changed_files=["ui/footer.tsx"],
            active_scope_name="footer-only",
            approval_receipt=signed,
            current_file_hashes={"ui/footer.tsx": _sha256("tampered")},
            receipt_secret=secret,
        ),
        _policy(require_receipt=True),
    )
    assert tampered_decision.conclusion == "failure"
    assert any(v.kind == "unapproved_edit" for v in tampered_decision.receipt.violations)
    assert "unapproved_edit" in tampered_decision.markdown_summary
