"""Strict semantic validator for ``AgentPolicy`` configuration documents."""

from __future__ import annotations

from typing import Dict, List, Literal

from pydantic import BaseModel, Field

from ..config import AgentPolicy

IssueSeverity = Literal["error", "warning"]


class PolicyIssue(BaseModel):
    """A single validation error or warning found in an ``AgentPolicy``."""

    severity: IssueSeverity
    code: str
    message: str
    location: str


class PolicyValidationReport(BaseModel):
    """Aggregated validation report for an ``AgentPolicy`` document."""

    valid: bool
    issues: List[PolicyIssue] = Field(default_factory=list)
    error_count: int = Field(default=0, ge=0)
    warning_count: int = Field(default=0, ge=0)


def validate_policy(policy: AgentPolicy) -> PolicyValidationReport:
    """Inspect *policy* for structural and operational misconfigurations.

    Errors (mark report invalid):
    - ``duplicate_scope_name``: two ``ScopeRule`` entries share the same name
    - ``duplicate_migration_rule``: two ``MigrationRule`` entries share the same name
    - ``empty_allowed_paths``: a ``ScopeRule`` defines no ``allowed_paths``

    Warnings:
    - ``overlapping_migration_globs``: multiple ``MigrationRule`` entries share identical ``file_globs``
    - ``empty_no_fly_zones``: ``no_fly_zones`` is empty
    - ``high_retry_budget``: ``guardrails.max_retries > 10``
    """
    issues: List[PolicyIssue] = []

    seen_scopes: Dict[str, int] = {}
    for idx, scope in enumerate(policy.allowed_scopes):
        if scope.name in seen_scopes:
            issues.append(
                PolicyIssue(
                    severity="error",
                    code="duplicate_scope_name",
                    message=f"Duplicate scope name '{scope.name}' (already defined at index {seen_scopes[scope.name]}).",
                    location=f"allowed_scopes[{idx}].name",
                )
            )
        else:
            seen_scopes[scope.name] = idx

        if not scope.allowed_paths:
            issues.append(
                PolicyIssue(
                    severity="error",
                    code="empty_allowed_paths",
                    message=f"Scope '{scope.name}' has an empty allowed_paths list.",
                    location=f"allowed_scopes[{idx}].allowed_paths",
                )
            )

    seen_rules: Dict[str, int] = {}
    glob_owners: Dict[str, List[str]] = {}
    for idx, rule in enumerate(policy.migration_rules):
        if rule.name in seen_rules:
            issues.append(
                PolicyIssue(
                    severity="error",
                    code="duplicate_migration_rule",
                    message=f"Duplicate migration rule name '{rule.name}' (already defined at index {seen_rules[rule.name]}).",
                    location=f"migration_rules[{idx}].name",
                )
            )
        else:
            seen_rules[rule.name] = idx

        for glob_pat in rule.file_globs:
            glob_owners.setdefault(glob_pat, []).append(rule.name)

    for glob_pat, owners in sorted(glob_owners.items()):
        if len(owners) > 1:
            issues.append(
                PolicyIssue(
                    severity="warning",
                    code="overlapping_migration_globs",
                    message=(
                        f"Migration glob '{glob_pat}' is shared by multiple rules: "
                        f"{', '.join(owners)}. Dry-run will flag matching files NEEDS_HUMAN_REVIEW."
                    ),
                    location="migration_rules[].file_globs",
                )
            )

    if not policy.no_fly_zones:
        issues.append(
            PolicyIssue(
                severity="warning",
                code="empty_no_fly_zones",
                message="no_fly_zones is empty; no paths are permanently frozen.",
                location="no_fly_zones",
            )
        )

    if policy.guardrails.max_retries > 10:
        issues.append(
            PolicyIssue(
                severity="warning",
                code="high_retry_budget",
                message=f"guardrails.max_retries is {policy.guardrails.max_retries} (> 10), which may cause long retry loops.",
                location="guardrails.max_retries",
            )
        )

    error_count = sum(1 for i in issues if i.severity == "error")
    warning_count = sum(1 for i in issues if i.severity == "warning")
    return PolicyValidationReport(
        valid=(error_count == 0),
        issues=issues,
        error_count=error_count,
        warning_count=warning_count,
    )
