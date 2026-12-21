"""Deterministic policy evaluation engine for the GitHub Agent.

Implements path-based No-Fly Zone checking, scope guardrails, and
out-of-scope detection against a loaded AgentPolicy model.

Provides:
- PolicyViolation / PolicyCheckResult dataclasses
- Path normalization + glob matching (fnmatch + ** support)
- evaluate_changed_files() returning a PolicyCheckResult
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional

import fnmatch

from ..config import AgentPolicy


class Severity(str, Enum):
    """Severity of a policy violation."""

    ERROR = "error"
    WARNING = "warning"


@dataclass
class PolicyViolation:
    """A single deterministic policy violation found during a changed-file check."""

    kind: str
    path: str
    rule: str  # e.g. "no_fly_zones", "scope:footer-only"
    message: str
    severity: Severity


@dataclass
class PolicyCheckResult:
    """Result of evaluating a set of changed files against a policy."""

    passed: bool
    violations: List[PolicyViolation] = field(default_factory=list)
    checked_files: List[str] = field(default_factory=list)
    no_fly_hits: List[str] = field(default_factory=list)
    out_of_scope_hits: List[str] = field(default_factory=list)


# ---- Path helpers ----

def normalize_path(filepath: str) -> str:
    """Normalize a filepath for consistent cross-platform matching.

    - Strips leading "./"
    - Replaces backslashes with forward slashes
    - Preserves the relative path structure
    """
    fp = filepath.strip()
    # Remove leading "./"
    if fp.startswith("./"):
        fp = fp[2:]
    # Normalise separators
    fp = fp.replace("\\", "/")
    return fp


def normalize_pattern(pattern: str) -> str:
    """Normalize a glob pattern for matching."""
    pat = pattern.strip()
    # Collapse duplicate slashes
    while "//" in pat:
        pat = pat.replace("//", "/")
    return pat


def matches_pattern(path: str, pattern: str) -> bool:
    """Check if *path* matches *pattern* using fnmatch + ** support.

    Supported semantics:
    - ``*`` and ``?`` are fnmatch wildcards (same as :func:`fnmatch.fnmatchcase`)
    - A pattern ending in ``/**`` matches any strict descendant (``auth/**``
      matches ``auth/login.py`` but not ``auth`` itself)
    - A pattern starting with ``**/`` matches paths with any directory prefix
      for the remainder, e.g. ``**/login.py`` matches ``auth/login.py``
    - Otherwise, exact match or fnmatch wildcard match
    """
    fp = normalize_path(path)
    pat = normalize_pattern(pattern)

    # Pattern ends with "/**" -> strict descendant of the prefix
    if pat.endswith("/**"):
        prefix = pat[: -len("/**")]  # strip "/**"
        return fp.startswith(prefix + "/")

    # Pattern starts with "**/"
    if pat.startswith("**/"):
        rest = pat[len("**/"):]
        # Exact match on the remainder itself
        if fnmatch.fnmatchcase(fp, rest):
            return True
        # Match if the remainder is the last component of the path
        if "/" not in rest and "/" in fp and fnmatch.fnmatchcase(fp.split("/")[-1], rest):
            return True
        return False

    # Standard glob (fnmatch) or exact match
    if "*" in pat or "?" in pat:
        return fnmatch.fnmatchcase(fp, pat)
    return fp == pat


# ---- Core logic ----

def _check_no_fly_zone(
    filepath: str,
    policy: AgentPolicy,
    has_no_fly_override: bool,
) -> tuple[bool, str]:
    """Returns ``(is_blocking, message)``.

    If ``has_no_fly_override`` is False and the file matches a no-fly zone,
    the hit is blocking (severity error). If True, the match is recorded
    as an auditable warning.
    """
    for nz in policy.no_fly_zones:
        if matches_pattern(filepath, nz):
            if has_no_fly_override:
                return False, f"File {filepath} matches no-fly zone '{nz}' but override label is active."
            else:
                return True, f"File {filepath} matches no-fly zone '{nz}'."
    return False, ""


def _find_scope_rule(policy: AgentPolicy, active_scope_name: str) -> Optional[object]:
    """Look up a ScopeRule by its ``name`` in the policy."""
    for s in policy.allowed_scopes:
        if s.name == active_scope_name:
            return s
    return None


def _check_active_scope(
    filepath: str,
    policy: AgentPolicy,
    active_scope_name: str,
) -> tuple[bool, str]:
    """Check whether *filepath* is inside the allowed paths of the active scope.

    Returns ``(in_scope, message)``. Raises ``ValueError`` if the scope name
    is not found in the policy.
    """
    scope_rule = _find_scope_rule(policy, active_scope_name)
    if scope_rule is None:
        raise ValueError(
            f"Unknown active scope name '{active_scope_name}'. "
            f"Available scopes: {[s.name for s in policy.allowed_scopes]}"
        )

    for allowed in scope_rule.allowed_paths:
        if matches_pattern(filepath, allowed):
            return True, f"File {filepath} is within allowed path '{allowed}' for scope '{active_scope_name}'."

    # Build a helpful message showing what paths *are* allowed
    allowed_list = ", ".join(scope_rule.allowed_paths) if scope_rule.allowed_paths else "(none)"
    return False, f"File {filepath} is NOT within allowed paths for scope '{active_scope_name}'. Allowed: {allowed_list}."


def evaluate_changed_files(
    changed_files: List[str],
    policy: AgentPolicy,
    active_scope_name: Optional[str] = None,
    has_no_fly_override: bool = False,
) -> PolicyCheckResult:
    """Deterministically evaluate a list of changed files against a policy.

    Rules applied (in order per file):
    1. No-Fly Zone check — blocks permanently frozen paths.
       If ``has_no_fly_override`` is True, the blocking error is converted
       to an auditable warning (``kind="no_fly_zone_override"``).
    2. Active-scope check — if ``active_scope_name`` is provided, every
       changed file must fall within one of that scope's ``allowed_paths``.
       Violations are always severity ``error``.
    """
    violations: List[PolicyViolation] = []
    checked_files: List[str] = []
    no_fly_hits: List[str] = []
    out_of_scope_hits: List[str] = []

    if active_scope_name is not None and _find_scope_rule(policy, active_scope_name) is None:
        raise ValueError(
            f"Unknown active scope name '{active_scope_name}'. "
            f"Available scopes: {[s.name for s in policy.allowed_scopes]}"
        )

    for filepath in changed_files:
        fp = normalize_path(filepath)
        checked_files.append(fp)

        # --- No-Fly Zone check ---
        blocking, nf_message = _check_no_fly_zone(fp, policy, has_no_fly_override)
        if blocking:
            violations.append(
                PolicyViolation(
                    kind="no_fly_zone",
                    path=fp,
                    rule="no_fly_zones",
                    message=nf_message,
                    severity=Severity.ERROR,
                )
            )
            no_fly_hits.append(fp)
        elif has_no_fly_override and nf_message:
            # Override flag turned a blocking error into an auditable warning
            violations.append(
                PolicyViolation(
                    kind="no_fly_zone_override",
                    path=fp,
                    rule="no_fly_zones",
                    message=nf_message,
                    severity=Severity.WARNING,
                )
            )
            no_fly_hits.append(fp)

        # --- Active scope check ---
        if active_scope_name is not None:
            in_scope, scope_message = _check_active_scope(fp, policy, active_scope_name)
            if not in_scope:
                violations.append(
                    PolicyViolation(
                        kind="out_of_scope",
                        path=fp,
                        rule=f"scope:{active_scope_name}",
                        message=scope_message,
                        severity=Severity.ERROR,
                    )
                )
                out_of_scope_hits.append(fp)

    passed = all(v.severity != Severity.ERROR for v in violations)

    return PolicyCheckResult(
        passed=passed,
        violations=violations,
        checked_files=checked_files,
        no_fly_hits=no_fly_hits,
        out_of_scope_hits=out_of_scope_hits,
    )
