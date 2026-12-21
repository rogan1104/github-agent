"""Append-only JSONL audit log and summary metrics for guardrail evaluations."""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Literal, Optional, Union

from pydantic import BaseModel, Field

from .github_app.merge_gate import MergeGateDecision

AuditSource = Literal["cli", "webhook", "api", "workflow"]
DEFAULT_AUDIT_LOG_PATH = Path(".github-agent/audit.jsonl")


class AuditEntry(BaseModel):
    """One recorded guardrail evaluation in the append-only JSONL audit log."""

    timestamp: str
    overall_status: Literal["PASS", "BLOCKED"]
    scope_name: Optional[str] = None
    intent: Optional[str] = None
    scope_match_pct: float = Field(ge=0.0, le=100.0)
    checked_files_count: int = Field(ge=0)
    no_fly_hits_count: int = Field(ge=0)
    ast_drift_count: int = Field(ge=0)
    violation_kinds: List[str] = Field(default_factory=list)
    test_status: str = "NOT_RUN"
    retry_count: int = Field(default=0, ge=0)
    source: AuditSource = "cli"


class AuditSummary(BaseModel):
    """Aggregated metrics across recent guardrail evaluations."""

    total_runs: int = Field(default=0, ge=0)
    pass_count: int = Field(default=0, ge=0)
    blocked_count: int = Field(default=0, ge=0)
    pass_rate_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    avg_scope_match_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    top_violation_kinds: Dict[str, int] = Field(default_factory=dict)
    recent_entries: List[AuditEntry] = Field(default_factory=list)


def append_audit_entry(
    decision: MergeGateDecision,
    log_path: Union[str, Path] = DEFAULT_AUDIT_LOG_PATH,
    scope_name: Optional[str] = None,
    intent: Optional[str] = None,
    source: AuditSource = "cli",
) -> AuditEntry:
    """Append a single ``MergeGateDecision`` to the JSONL audit log."""
    r = decision.receipt
    entry = AuditEntry(
        timestamp=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        overall_status=r.overall_status,
        scope_name=scope_name,
        intent=intent,
        scope_match_pct=r.scope_match_pct,
        checked_files_count=len(r.checked_files),
        no_fly_hits_count=len(r.no_fly_hits),
        ast_drift_count=r.ast_drift_count,
        violation_kinds=[v.kind for v in r.violations],
        test_status=r.test_status,
        retry_count=r.retry_count,
        source=source,
    )
    target = Path(log_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as handle:
        handle.write(entry.model_dump_json() + "\n")
    return entry


def read_audit_entries(
    log_path: Union[str, Path] = DEFAULT_AUDIT_LOG_PATH,
    limit: int = 50,
) -> List[AuditEntry]:
    """Read up to *limit* most recent ``AuditEntry`` records (returns ``[]`` if missing)."""
    target = Path(log_path)
    if not target.is_file():
        return []

    entries: List[AuditEntry] = []
    with target.open("r", encoding="utf-8") as handle:
        for line in handle:
            text = line.strip()
            if not text:
                continue
            entries.append(AuditEntry.model_validate(json.loads(text)))

    if limit > 0:
        return entries[-limit:]
    return entries


def summarize_audit_history(
    log_path: Union[str, Path] = DEFAULT_AUDIT_LOG_PATH,
    limit: int = 20,
) -> AuditSummary:
    """Compute pass rate, average scope match, and top violation kinds from JSONL."""
    entries = read_audit_entries(log_path, limit=limit)
    if not entries:
        return AuditSummary()

    total = len(entries)
    pass_count = sum(1 for e in entries if e.overall_status == "PASS")
    blocked_count = total - pass_count
    pass_rate = round((pass_count / total) * 100.0, 1)
    avg_scope = round(sum(e.scope_match_pct for e in entries) / total, 1)

    counter: Counter[str] = Counter()
    for e in entries:
        counter.update(e.violation_kinds)

    return AuditSummary(
        total_runs=total,
        pass_count=pass_count,
        blocked_count=blocked_count,
        pass_rate_pct=pass_rate,
        avg_scope_match_pct=avg_scope,
        top_violation_kinds=dict(counter.most_common()),
        recent_entries=list(reversed(entries)),
    )
