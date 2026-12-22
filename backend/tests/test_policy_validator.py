"""Unit tests for the strict policy validator and CLI validate-policy command."""

from __future__ import annotations

import json

from app.cli import main as cli_main
from app.config import AgentPolicy, GuardrailsConfig, MigrationRule, ScopeRule
from app.guardrails import validate_policy


def test_valid_policy_passes_with_zero_issues():
    policy = AgentPolicy(
        version="1.0",
        no_fly_zones=["auth/**"],
        allowed_scopes=[ScopeRule(name="ui", allowed_paths=["ui/**"])],
        migration_rules=[
            MigrationRule(
                name="v1_to_v2",
                source_pattern="legacy/*.py",
                target_pattern="modern/*.py",
                file_globs=["legacy/*.py"],
            )
        ],
        guardrails=GuardrailsConfig(max_retries=3),
    )
    report = validate_policy(policy)
    assert report.valid is True
    assert report.error_count == 0
    assert report.warning_count == 0
    assert report.issues == []


def test_duplicate_names_and_empty_allowed_paths_are_errors():
    policy = AgentPolicy(
        version="1.0",
        no_fly_zones=["auth/**"],
        allowed_scopes=[
            ScopeRule(name="dup", allowed_paths=["a/**"]),
            ScopeRule(name="dup", allowed_paths=[]),
        ],
        migration_rules=[
            MigrationRule(name="m1", source_pattern="a/*", target_pattern="b/*"),
            MigrationRule(name="m1", source_pattern="c/*", target_pattern="d/*"),
        ],
    )
    report = validate_policy(policy)
    assert report.valid is False
    codes = {i.code for i in report.issues}
    assert "duplicate_scope_name" in codes
    assert "empty_allowed_paths" in codes
    assert "duplicate_migration_rule" in codes


def test_overlapping_globs_empty_no_fly_and_high_retries_are_warnings():
    policy = AgentPolicy(
        version="1.0",
        no_fly_zones=[],
        allowed_scopes=[ScopeRule(name="ui", allowed_paths=["ui/**"])],
        migration_rules=[
            MigrationRule(name="m1", source_pattern="a/*", target_pattern="b/*", file_globs=["**/*.py"]),
            MigrationRule(name="m2", source_pattern="c/*", target_pattern="d/*", file_globs=["**/*.py"]),
        ],
        guardrails=GuardrailsConfig(max_retries=15),
    )
    report = validate_policy(policy)
    assert report.valid is True
    assert report.error_count == 0
    codes = {i.code for i in report.issues}
    assert "overlapping_migration_globs" in codes
    assert "empty_no_fly_zones" in codes
    assert "high_retry_budget" in codes


def test_cli_validate_policy_strict_exit_codes(tmp_path, capsys):
    warn_policy = tmp_path / "warn.yml"
    warn_policy.write_text('version: "1.0"\nno_fly_zones: []\n', encoding="utf-8")

    rc_normal = cli_main(["validate-policy", "--policy", str(warn_policy), "--json"])
    assert rc_normal == 0
    data = json.loads(capsys.readouterr().out)
    assert data["valid"] is True
    assert data["warning_count"] == 1

    rc_strict = cli_main(["validate-policy", "--policy", str(warn_policy), "--strict"])
    assert rc_strict == 1
