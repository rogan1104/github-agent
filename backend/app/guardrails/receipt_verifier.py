"""Signed Approval Receipt schema, canonicalization, signing, and verification.

Uses a canonical JSON format shared with ``ide-extension/src/approvalReceipts.ts``:
- Excludes the top-level ``signature`` field
- Recursively sorts all object keys in lexicographical order
- Serializes with compact separators (``,`` and ``:``), no whitespace, UTF-8
- Signs with HMAC-SHA256 formatted as ``sha256=<lowercase-hex>``
"""

from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from .policy_engine import PolicyViolation, Severity, normalize_path


class ApprovalReceipt(BaseModel):
    """Human-approved, cryptographically signed receipt for a scoped edit set."""

    version: str = "1.0"
    task_name: str
    intent: str
    scope_name: Optional[str] = None
    approved_files: Dict[str, str] = Field(default_factory=dict)
    approved_at: str
    author: str
    signature: str = ""


def canonical_receipt_payload(receipt_dict: Dict[str, Any]) -> bytes:
    """Serialize a receipt dict into canonical sorted-keys UTF-8 JSON bytes.

    The ``signature`` field is always excluded so signing and verification
    produce identical byte sequences across Python and TypeScript.
    """
    unsigned = {key: value for key, value in receipt_dict.items() if key != "signature"}
    serialized = json.dumps(
        unsigned,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return serialized.encode("utf-8")


def compute_receipt_signature(receipt_dict: Dict[str, Any], secret: str) -> str:
    """Compute the ``sha256=<hex>`` HMAC-SHA256 signature for a receipt dict."""
    if not secret:
        raise ValueError("Receipt signing secret must not be empty.")
    payload = canonical_receipt_payload(receipt_dict)
    digest = hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def sign_receipt(receipt: ApprovalReceipt, secret: str) -> ApprovalReceipt:
    """Return a copy of *receipt* with normalized paths and a valid HMAC signature."""
    normalized_files = {
        normalize_path(path): digest.lower()
        for path, digest in receipt.approved_files.items()
    }
    unsigned = receipt.model_copy(
        update={"approved_files": normalized_files, "signature": ""}
    )
    signature = compute_receipt_signature(unsigned.model_dump(), secret)
    return unsigned.model_copy(update={"signature": signature})


def verify_approval_receipt(
    receipt: ApprovalReceipt,
    current_file_hashes: Dict[str, str],
    secret: str,
) -> List[PolicyViolation]:
    """Verify receipt HMAC signature and confirm all current file hashes match.

    Returns a list of blocking :class:`PolicyViolation` instances (empty when valid):
    - ``invalid_approval_signature``: missing/malformed/mismatched HMAC signature
    - ``unapproved_file``: file present in ``current_file_hashes`` but absent from
      ``receipt.approved_files``
    - ``unapproved_edit``: file hash differs from the hash recorded at approval time
    """
    violations: List[PolicyViolation] = []

    if not secret or not receipt.signature or not receipt.signature.startswith("sha256="):
        violations.append(
            PolicyViolation(
                kind="invalid_approval_signature",
                path="(receipt)",
                rule="approval_receipt",
                message="Approval receipt signature is missing or malformed.",
                severity=Severity.ERROR,
            )
        )
    else:
        expected_sig = compute_receipt_signature(receipt.model_dump(), secret)
        if not hmac.compare_digest(expected_sig, receipt.signature.strip()):
            violations.append(
                PolicyViolation(
                    kind="invalid_approval_signature",
                    path="(receipt)",
                    rule="approval_receipt",
                    message="Approval receipt HMAC-SHA256 signature verification failed.",
                    severity=Severity.ERROR,
                )
            )

    approved_normalized = {
        normalize_path(path): digest.lower()
        for path, digest in receipt.approved_files.items()
    }

    for raw_path, raw_hash in sorted(current_file_hashes.items()):
        norm_path = normalize_path(raw_path)
        current_hash = raw_hash.lower()
        if norm_path not in approved_normalized:
            violations.append(
                PolicyViolation(
                    kind="unapproved_file",
                    path=norm_path,
                    rule="approval_receipt",
                    message=(
                        f"File '{norm_path}' is not listed in the signed approval receipt "
                        f"for task '{receipt.task_name}'."
                    ),
                    severity=Severity.ERROR,
                )
            )
        elif approved_normalized[norm_path] != current_hash:
            violations.append(
                PolicyViolation(
                    kind="unapproved_edit",
                    path=norm_path,
                    rule="approval_receipt",
                    message=(
                        f"File '{norm_path}' was modified after approval "
                        f"(approved={approved_normalized[norm_path][:12]}..., "
                        f"current={current_hash[:12]}...)."
                    ),
                    severity=Severity.ERROR,
                )
            )

    return violations
