"""Merge gate orchestrator combining policy checks, AST diffing, and receipts."""

from __future__ import annotations

from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, Field

from ..config import AgentPolicy
from ..guardrails.ast_checker import (
    build_caller_impact_map,
    check_symbol_scope,
    diff_modified_symbols,
    get_parser_backend,
)
from ..guardrails.js_ast_checker import (
    diff_modified_js_symbols,
    is_js_ts_file,
)
from ..guardrails.intent_checker import check_intent_alignment
from ..guardrails.policy_engine import (
    PolicyViolation,
    Severity,
    evaluate_changed_files,
    normalize_path,
)
from ..guardrails.receipt import (
    PRVerificationReceipt,
    TestStatus,
    render_receipt_markdown,
)
from ..guardrails.receipt_verifier import (
    ApprovalReceipt,
    verify_approval_receipt,
)
from ..guardrails.secret_scanner import scan_diff_for_secrets


class FileDiff(BaseModel):
    """Before/after source snapshot for a single modified file."""

    path: str
    before_source: str
    after_source: str


class EvaluationRequest(BaseModel):
    """Input payload for deterministic PR merge-gate evaluation."""

    changed_files: List[str] = Field(default_factory=list)
    active_scope_name: Optional[str] = None
    has_no_fly_override: bool = False
    file_diffs: Optional[List[FileDiff]] = None
    repo_files: Optional[Dict[str, str]] = None
    test_status: TestStatus = "NOT_RUN"
    retry_count: int = Field(default=0, ge=0)
    approval_receipt: Optional[ApprovalReceipt] = None
    current_file_hashes: Optional[Dict[str, str]] = None
    receipt_secret: Optional[str] = None
    intent: Optional[str] = None


class MergeGateDecision(BaseModel):
    """Final merge-gate decision with structured receipt and Markdown summary."""

    conclusion: Literal["success", "failure"]
    receipt: PRVerificationReceipt
    markdown_summary: str


def _get_allowed_symbols(policy: AgentPolicy, active_scope_name: Optional[str]) -> List[str]:
    if active_scope_name is None:
        return []
    for scope in policy.allowed_scopes:
        if scope.name == active_scope_name:
            return list(scope.allowed_symbols)
    return []


def _get_scope_intent(policy: AgentPolicy, active_scope_name: Optional[str]) -> Optional[str]:
    if active_scope_name is None:
        return None
    for scope in policy.allowed_scopes:
        if scope.name == active_scope_name:
            return scope.intent
    return None


def _format_caller_impact_summary(impacts: list) -> List[str]:
    summary: List[str] = []
    for impact in impacts:
        if not impact.callers:
            continue
        by_file: Dict[str, List[int]] = {}
        for ref in impact.callers:
            by_file.setdefault(ref.file, []).append(ref.line)
        targets = ", ".join(
            f"`{fp}` (line{'s' if len(lines) > 1 else ''} {', '.join(str(ln) for ln in lines)})"
            for fp, lines in sorted(by_file.items())
        )
        summary.append(f"`{impact.source_file}::{impact.symbol}` -> {targets}")
    return summary


def evaluate_pull_request(
    request: EvaluationRequest,
    policy: AgentPolicy,
) -> MergeGateDecision:
    """Run all deterministic Phase 1 guardrails and produce a merge-gate decision.

    Steps:
    1. File-level No-Fly Zone and active-scope evaluation (raises ``ValueError``
       on unknown ``active_scope_name``).
    2. For each Python file in ``request.file_diffs``, compute symbol diff, flag
       syntax errors as blocking violations, and check symbol-level scope locks.
    3. If ``request.repo_files`` is provided, trace downstream callers of modified
       symbols.
    4. Assemble ``PRVerificationReceipt`` and render its Markdown audit card.
    """
    policy_result = evaluate_changed_files(
        changed_files=request.changed_files,
        policy=policy,
        active_scope_name=request.active_scope_name,
        has_no_fly_override=request.has_no_fly_override,
    )

    violations: List[PolicyViolation] = list(policy_result.violations)
    allowed_symbols = _get_allowed_symbols(policy, request.active_scope_name)
    modified_by_file: Dict[str, List[str]] = {}
    parser_backend = get_parser_backend()

    for file_diff in request.file_diffs or []:
        norm_path = normalize_path(file_diff.path)
        if norm_path.endswith(".py"):
            diff = diff_modified_symbols(file_diff.before_source, file_diff.after_source)
        elif is_js_ts_file(norm_path):
            diff = diff_modified_js_symbols(file_diff.before_source, file_diff.after_source)
        else:
            continue

        parser_backend = diff.backend

        if not diff.syntax_valid:
            violations.append(
                PolicyViolation(
                    kind="syntax_error",
                    path=norm_path,
                    rule=f"ast_syntax:{norm_path}",
                    message=f"Syntax error while parsing {norm_path}: {diff.syntax_error}",
                    severity=Severity.ERROR,
                )
            )
            continue

        changed_symbol_names = [
            sym.qualified_name
            for sym in (diff.added + diff.modified + diff.removed)
        ]
        if changed_symbol_names:
            modified_by_file[norm_path] = changed_symbol_names

        violations.extend(check_symbol_scope(diff, allowed_symbols, norm_path))

    caller_impact_files = 0
    caller_impact_summary: List[str] = []
    if request.repo_files and modified_by_file:
        impact_result = build_caller_impact_map(request.repo_files, modified_by_file)
        caller_impact_files = impact_result.total_affected_files
        caller_impact_summary = _format_caller_impact_summary(impact_result.impacts)

    effective_intent = request.intent or _get_scope_intent(policy, request.active_scope_name)
    intent_alignment_score: Optional[float] = None
    if effective_intent and request.file_diffs:
        intent_res = check_intent_alignment(effective_intent, request.file_diffs)
        intent_alignment_score = intent_res.alignment_score
        for finding in intent_res.findings:
            violations.append(
                PolicyViolation(
                    kind="intent_drift",
                    path=finding.path,
                    rule="intent_alignment",
                    message=finding.reason,
                    severity=finding.severity,
                )
            )

    if request.file_diffs:
        secret_findings = scan_diff_for_secrets(request.file_diffs)
        for sf in secret_findings:
            violations.append(
                PolicyViolation(
                    kind="secret_detected",
                    path=normalize_path(sf.path),
                    rule=f"secret_scan:{sf.rule}",
                    message=(
                        f"Potential hardcoded secret ({sf.rule}) detected at "
                        f"{sf.path}:{sf.line_number} ({sf.masked_preview})."
                    ),
                    severity=Severity.ERROR,
                )
            )

    if policy.guardrails.require_approval_receipt and request.receipt_secret:
        if request.approval_receipt is None:
            violations.append(
                PolicyViolation(
                    kind="missing_approval_receipt",
                    path="(receipt)",
                    rule="approval_receipt",
                    message="Policy requires a signed approval receipt, but none was provided.",
                    severity=Severity.ERROR,
                )
            )
        else:
            violations.extend(
                verify_approval_receipt(
                    receipt=request.approval_receipt,
                    current_file_hashes=request.current_file_hashes or {},
                    secret=request.receipt_secret,
                )
            )

    total_files = len(policy_result.checked_files)
    if total_files == 0:
        scope_match_pct = 100.0
    else:
        in_scope_count = max(0, total_files - len(policy_result.out_of_scope_hits))
        scope_match_pct = round((in_scope_count / total_files) * 100.0, 1)

    ast_drift_count = sum(1 for v in violations if v.kind == "ast_scope_drift")
    no_fly_override_used = bool(
        request.has_no_fly_override
        and any(v.kind == "no_fly_zone_override" for v in violations)
    )

    has_blocking = any(v.severity == Severity.ERROR for v in violations) or request.test_status == "FAILED"
    overall_status: Literal["PASS", "BLOCKED"] = "BLOCKED" if has_blocking else "PASS"
    conclusion: Literal["success", "failure"] = "failure" if has_blocking else "success"

    receipt = PRVerificationReceipt(
        overall_status=overall_status,
        scope_match_pct=scope_match_pct,
        checked_files=policy_result.checked_files,
        no_fly_hits=policy_result.no_fly_hits,
        no_fly_override_used=no_fly_override_used,
        ast_drift_count=ast_drift_count,
        caller_impact_files=caller_impact_files,
        caller_impact_summary=caller_impact_summary,
        violations=violations,
        test_status=request.test_status,
        retry_count=request.retry_count,
        parser_backend=parser_backend,
        intent_alignment_score=intent_alignment_score,
    )

    return MergeGateDecision(
        conclusion=conclusion,
        receipt=receipt,
        markdown_summary=render_receipt_markdown(receipt),
    )
