"""Unit tests for the GitHub Agent Policy Engine (Prompt 1A)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

# Import from the project root package; running pytest from `backend/` puts
# `backend/` on sys.path, so relative imports resolve as:
from app.config import load_policy, AgentPolicy, GuardrailsConfig, ScopeRule, MigrationRule
from app.guardrails.policy_engine import (
    evaluate_changed_files,
    PolicyCheckResult,
    PolicyViolation,
    Severity,
    matches_pattern,
    normalize_path,
)

# ---------------------------------------------------------------------------
# Fixtures & helpers
# ---------------------------------------------------------------------------

POLICY_PATH = Path(__file__).resolve().parent.parent.parent / "agent-policy.example.yml"


def load_fixture():
    """Return the validated AgentPolicy fixture from the repo-root yaml."""
    return load_policy(str(POLICY_PATH))


# ---------------------------------------------------------------------------
# 1. Config / schema / load_policy
# ---------------------------------------------------------------------------


def test_load_valid_policy():
    policy = load_fixture()
    assert isinstance(policy, AgentPolicy)
    assert policy.version == "1.0"
    assert isinstance(policy.no_fly_zones, list)
    assert len(policy.no_fly_zones) > 0  # auth/**, .env*, Dockerfile, .github/workflows/**
    assert isinstance(policy.allowed_scopes, list)
    assert len(policy.allowed_scopes) >= 2  # footer-only, migration
    assert isinstance(policy.migration_rules, list)
    assert isinstance(policy.guardrails, GuardrailsConfig)


def test_load_nonexistent_policy():
    with pytest.raises(FileNotFoundError):
        load_policy("/nonexistent/path/agent-policy.yml")


def test_load_invalid_yaml(tmp_path):
    bad = tmp_path / "bad.yml"
    bad.write_text(":\n  - unquoted:\n    key: value\n  ???")
    with pytest.raises(ValueError):
        load_policy(str(bad))


def test_load_missing_file():
    with pytest.raises(FileNotFoundError):
        load_policy("/absolutely/not/here.yml")


def test_policy_schema_roundtrip():
    """After loading, re-serialize and re-validate should be lossless."""
    policy = load_fixture()
    data = policy.model_dump()
    assert policy.version == data["version"]
    assert policy.guardrails.max_retries == data["guardrails"]["max_retries"]
    assert policy.no_fly_zones == data["no_fly_zones"]


# ---------------------------------------------------------------------------
# 2. matches_pattern / normalize_path
# ---------------------------------------------------------------------------


def test_normalize_path_removes_leading_dot_slash():
    assert normalize_path("./auth/login.py") == "auth/login.py"


def test_normalize_path_windows_backslash():
    assert normalize_path("auth\\login.py") == "auth/login.py"


def test_matches_pattern_exact():
    assert matches_pattern("auth/login.py", "auth/login.py") is True
    assert matches_pattern("auth/login.py", "auth/other.py") is False


def test_matches_pattern_glob_star():
    assert matches_pattern("auth/login.py", "auth/*.py") is True
    assert matches_pattern("auth/login.py", "auth/*.tsx") is False
    assert matches_pattern(".env", ".env*") is True
    assert matches_pattern(".env.local", ".env*") is True
    assert matches_pattern(".env.prod", ".env*") is True


def test_matches_pattern_trailing_double_slash():
    # auth/** matches auth/login.py and auth/sub/deep.py
    assert matches_pattern("auth/login.py", "auth/**") is True
    assert matches_pattern("auth/sub/deep/file.py", "auth/**") is True
    # auth itself should NOT match auth/**
    assert matches_pattern("auth", "auth/**") is False


def test_matches_pattern_leading_double_slash():
    # **/login.py should match auth/login.py
    assert matches_pattern("auth/login.py", "**/login.py") is True
    assert matches_pattern("login.py", "**/login.py") is True


# ---------------------------------------------------------------------------
# 3. evaluate_changed_files — No-Fly Zone blocking
# ---------------------------------------------------------------------------


def test_no_fly_zone_blocks_auth_login():
    policy = load_fixture()
    result = evaluate_changed_files(
        changed_files=["auth/login.py"],
        policy=policy,
        active_scope_name=None,
        has_no_fly_override=False,
    )
    assert not result.passed
    nf_violations = [v for v in result.violations if v.kind == "no_fly_zone"]
    assert len(nf_violations) >= 1


def test_no_fly_zone_blocks_dockerfile():
    policy = load_fixture()
    result = evaluate_changed_files(
        changed_files=["Dockerfile"],
        policy=policy,
        active_scope_name=None,
        has_no_fly_override=False,
    )
    assert not result.passed
    df_violations = [v for v in result.violations if v.kind == "no_fly_zone"]
    assert len(df_violations) >= 1


def test_no_fly_zone_blocks_dot_env():
    policy = load_fixture()
    result = evaluate_changed_files(
        changed_files=[".env"],
        policy=policy,
        active_scope_name=None,
        has_no_fly_override=False,
    )
    assert not result.passed
    env_violations = [v for v in result.violations if v.kind == "no_fly_zone"]
    assert len(env_violations) >= 1


def test_no_fly_zone_blocks_github_workflows():
    policy = load_fixture()
    result = evaluate_changed_files(
        changed_files=[".github/workflows/ci.yml"],
        policy=policy,
        active_scope_name=None,
        has_no_fly_override=False,
    )
    assert not result.passed
    gw_violations = [v for v in result.violations if v.kind == "no_fly_zone"]
    assert len(gw_violations) >= 1


# ---------------------------------------------------------------------------
# 4. No-Fly Zone override converts error -> warning
# ---------------------------------------------------------------------------


def test_no_fly_zone_override_flag_converts_error():
    policy = load_fixture()
    result = evaluate_changed_files(
        changed_files=["auth/login.py"],
        policy=policy,
        active_scope_name=None,
        has_no_fly_override=True,
    )
    # Should still have a "no_fly_zone_override" violation (auditable warning),
    # but passed may be True depending on whether other violations exist.
    nf_warnings = [v for v in result.violations if v.kind == "no_fly_zone_override"]
    assert len(nf_warnings) >= 1
    # The file should appear in no_fly_hits
    assert any(fp == "auth/login.py" for fp in result.no_fly_hits)


# ---------------------------------------------------------------------------
# 5. Active-scope check — in-scope passes, out-of-scope blocks
# ---------------------------------------------------------------------------


def test_active_scope_in_scope_passes():
    policy = load_fixture()
    # footer-only scope allows examples/footer.tsx and examples/src/Footer.tsx
    result = evaluate_changed_files(
        changed_files=["examples/footer.tsx"],
        policy=policy,
        active_scope_name="footer-only",
        has_no_fly_override=False,
    )
    assert result.passed
    assert len(result.out_of_scope_hits) == 0


def test_active_scope_out_of_scope_blocks():
    policy = load_fixture()
    # Editing header.tsx when scope is footer-only should block
    result = evaluate_changed_files(
        changed_files=["header.tsx"],
        policy=policy,
        active_scope_name="footer-only",
        has_no_fly_override=False,
    )
    assert not result.passed
    # out_of_scope_hits should contain header.tsx
    assert "header.tsx" in result.out_of_scope_hits
    # And a violation should exist
    out_violations = [v for v in result.violations if v.kind == "out_of_scope"]
    assert len(out_violations) >= 1


def test_active_scope_unknown_name_raises():
    policy = load_fixture()
    with pytest.raises(ValueError):
        evaluate_changed_files(
            changed_files=["somefile.py"],
            policy=policy,
            active_scope_name="nonexistent-scope",
            has_no_fly_override=False,
        )


# ---------------------------------------------------------------------------
# 6. Path normalization
# ---------------------------------------------------------------------------


def test_normalize_path_variants():
    assert normalize_path("./auth/login.py") == "auth/login.py"
    assert normalize_path("auth/login.py") == "auth/login.py"
    assert normalize_path(r"auth\login.py") == "auth/login.py"


def test_no_fly_zone_override_ignores_clean_files():
    policy = load_fixture()
    result = evaluate_changed_files(
        changed_files=["examples/footer.tsx"],
        policy=policy,
        active_scope_name="footer-only",
        has_no_fly_override=True,
    )
    assert result.passed
    assert result.violations == []
    assert result.no_fly_hits == []


def test_no_fly_zone_blocking_populates_no_fly_hits():
    policy = load_fixture()
    result = evaluate_changed_files(
        changed_files=["auth/login.py"],
        policy=policy,
        active_scope_name=None,
        has_no_fly_override=False,
    )
    assert not result.passed
    assert result.no_fly_hits == ["auth/login.py"]
    nf_violations = [v for v in result.violations if v.kind == "no_fly_zone"]
    assert len(nf_violations) == 1
    assert nf_violations[0].severity == Severity.ERROR


def test_active_scope_unknown_name_with_empty_files_raises():
    policy = load_fixture()
    with pytest.raises(ValueError):
        evaluate_changed_files(
            changed_files=[],
            policy=policy,
            active_scope_name="nonexistent-scope",
            has_no_fly_override=False,
        )
