"""Read-only migration dry-run risk tiering engine."""

from __future__ import annotations

import ast
from enum import Enum
from typing import Dict, List

from pydantic import BaseModel, Field

from ..config import AgentPolicy
from ..guardrails.ast_checker import parse_python_symbols
from ..guardrails.policy_engine import matches_pattern, normalize_path

DYNAMIC_HAZARD_CALLS = frozenset(
    {"eval", "exec", "getattr", "setattr", "__import__", "globals", "locals"}
)


class RiskTier(str, Enum):
    """Deterministic migration risk classification for a single file."""

    SAFE_AUTO_MIGRATE = "SAFE_AUTO_MIGRATE"
    NEEDS_HUMAN_REVIEW = "NEEDS_HUMAN_REVIEW"
    DYNAMIC_RISKY = "DYNAMIC_RISKY"


class FileMigrationAssessment(BaseModel):
    """Risk assessment for one file during migration dry-run planning."""

    path: str
    tier: RiskTier
    matched_rules: List[str] = Field(default_factory=list)
    reasons: List[str] = Field(default_factory=list)
    symbol_count: int = Field(default=0, ge=0)


class DryRunReport(BaseModel):
    """Aggregated read-only migration plan and risk breakdown."""

    total_files: int = Field(default=0, ge=0)
    safe_count: int = Field(default=0, ge=0)
    review_count: int = Field(default=0, ge=0)
    risky_count: int = Field(default=0, ge=0)
    assessments: List[FileMigrationAssessment] = Field(default_factory=list)


def _find_dynamic_hazards(source: str) -> List[str]:
    """Return sorted names of dynamic Python calls found in *source*."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []

    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in DYNAMIC_HAZARD_CALLS:
                found.add(node.func.id)
    return sorted(found)


def run_migration_dry_run(
    repo_files: Dict[str, str],
    policy: AgentPolicy,
) -> DryRunReport:
    """Classify Python files in *repo_files* into deterministic risk tiers."""
    assessments: List[FileMigrationAssessment] = []
    safe_count = 0
    review_count = 0
    risky_count = 0

    for raw_path in sorted(repo_files.keys()):
        norm_path = normalize_path(raw_path)
        if not norm_path.endswith(".py"):
            continue
        source = repo_files[raw_path]

        parsed = parse_python_symbols(source)
        reasons: List[str] = []
        matched_rules: List[str] = []

        for rule in policy.migration_rules:
            matches_source = matches_pattern(norm_path, rule.source_pattern)
            matches_glob = any(matches_pattern(norm_path, g) for g in rule.file_globs)
            if matches_source or matches_glob:
                matched_rules.append(rule.name)

        hazards = _find_dynamic_hazards(source)
        no_fly_hit = any(matches_pattern(norm_path, nz) for nz in policy.no_fly_zones)

        if not parsed.syntax_valid:
            tier = RiskTier.NEEDS_HUMAN_REVIEW
            reasons.append(f"Syntax error detected: {parsed.syntax_error}")
        elif hazards:
            tier = RiskTier.DYNAMIC_RISKY
            reasons.append(f"Dynamic runtime constructs detected: {', '.join(hazards)}")
        elif no_fly_hit:
            tier = RiskTier.NEEDS_HUMAN_REVIEW
            reasons.append("File matches a No-Fly Zone pattern.")
        elif len(matched_rules) > 1:
            tier = RiskTier.NEEDS_HUMAN_REVIEW
            reasons.append(f"Multiple migration rules overlap: {', '.join(matched_rules)}")
        else:
            tier = RiskTier.SAFE_AUTO_MIGRATE
            if matched_rules:
                reasons.append(f"Matches rule(s): {', '.join(matched_rules)}")
            else:
                reasons.append("Static Python module with no dynamic hazards detected.")

        if tier == RiskTier.SAFE_AUTO_MIGRATE:
            safe_count += 1
        elif tier == RiskTier.NEEDS_HUMAN_REVIEW:
            review_count += 1
        else:
            risky_count += 1

        assessments.append(
            FileMigrationAssessment(
                path=norm_path,
                tier=tier,
                matched_rules=matched_rules,
                reasons=reasons,
                symbol_count=len(parsed.symbols),
            )
        )

    return DryRunReport(
        total_files=len(assessments),
        safe_count=safe_count,
        review_count=review_count,
        risky_count=risky_count,
        assessments=assessments,
    )
