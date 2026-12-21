"""PR Verification Receipt model and Markdown renderer."""

from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, Field

from .policy_engine import PolicyViolation, Severity

OverallStatus = Literal["PASS", "BLOCKED"]
TestStatus = Literal["NOT_RUN", "PASSED", "FAILED"]


class PRVerificationReceipt(BaseModel):
    """Structured audit summary attached to a PR check run or comment."""

    overall_status: OverallStatus
    scope_match_pct: float = Field(ge=0.0, le=100.0)
    checked_files: List[str] = Field(default_factory=list)
    no_fly_hits: List[str] = Field(default_factory=list)
    no_fly_override_used: bool = False
    ast_drift_count: int = Field(default=0, ge=0)
    caller_impact_files: int = Field(default=0, ge=0)
    caller_impact_summary: List[str] = Field(default_factory=list)
    violations: List[PolicyViolation] = Field(default_factory=list)
    test_status: TestStatus = "NOT_RUN"
    retry_count: int = Field(default=0, ge=0)
    parser_backend: str = "stdlib-ast"
    intent_alignment_score: Optional[float] = Field(default=None, ge=0.0, le=1.0)


def render_receipt_markdown(receipt: PRVerificationReceipt) -> str:
    """Render a compact, GitHub-friendly PR Audit Card in Markdown."""
    badge = "PASS" if receipt.overall_status == "PASS" else "BLOCKED"
    status_icon = "✅" if receipt.overall_status == "PASS" else "❌"

    lines: List[str] = [
        f"## {status_icon} GitHub Agent — PR Verification Receipt (`{badge}`)",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| Overall Status | **{receipt.overall_status}** |",
        f"| Scope Match | {receipt.scope_match_pct:.1f}% |",
        f"| Checked Files | {len(receipt.checked_files)} |",
        f"| No-Fly Zone Hits | {len(receipt.no_fly_hits)} |",
        f"| No-Fly Override Used | {'Yes' if receipt.no_fly_override_used else 'No'} |",
        f"| AST Scope Drift Violations | {receipt.ast_drift_count} |",
        f"| Caller Impact Files | {receipt.caller_impact_files} |",
        f"| Test Status | `{receipt.test_status}` |",
        f"| Retry Count | {receipt.retry_count} |",
        f"| Parser Backend | `{receipt.parser_backend}` |",
    ]

    if receipt.intent_alignment_score is not None:
        lines.append(f"| Intent Alignment | {receipt.intent_alignment_score * 100:.0f}% |")

    if receipt.caller_impact_summary:
        lines.extend(["", "### Caller Impact"])
        for entry in receipt.caller_impact_summary:
            lines.append(f"- {entry}")

    errors = [v for v in receipt.violations if v.severity == Severity.ERROR]
    warnings = [v for v in receipt.violations if v.severity == Severity.WARNING]

    if errors:
        lines.extend(["", "### Blocking Violations"])
        for v in errors:
            lines.append(f"- **`{v.kind}`** (`{v.path}`): {v.message}")

    if warnings:
        lines.extend(["", "### Warnings"])
        for v in warnings:
            lines.append(f"- **`{v.kind}`** (`{v.path}`): {v.message}")

    if not errors and not warnings:
        lines.extend(["", "_No policy or AST scope violations detected._"])

    return "\n".join(lines)
