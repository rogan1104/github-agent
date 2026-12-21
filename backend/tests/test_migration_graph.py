"""Unit tests for dry-run risk tiering, test backfill, and migration workflow."""

from __future__ import annotations

from app.config import AgentPolicy, GuardrailsConfig, MigrationRule, ScopeRule
from app.graph import (
    RiskTier,
    build_backfill_test_stub,
    find_untested_symbols,
    run_migration_dry_run,
    run_migration_workflow,
)


def _policy(max_retries: int = 2) -> AgentPolicy:
    return AgentPolicy(
        version="1.0",
        no_fly_zones=["auth/**"],
        allowed_scopes=[
            ScopeRule(
                name="app-scope",
                allowed_paths=["app.py"],
                allowed_symbols=["double"],
                intent="Migrate double function",
            ),
        ],
        migration_rules=[
            MigrationRule(
                name="v1_to_v2",
                source_pattern="app.py",
                target_pattern="app.py",
                file_globs=["*.py"],
            )
        ],
        guardrails=GuardrailsConfig(max_retries=max_retries, require_approval_receipt=False),
    )


def _base_repo() -> dict:
    return {
        "app.py": "def double(x):\n    return x * 2\n",
        "test_app.py": "from app import double\n\ndef test_double():\n    assert double(3) == 6\n",
    }


def test_run_migration_dry_run_classifies_safe_vs_dynamic_risky():
    repo = {
        "clean.py": "def add(a, b):\n    return a + b\n",
        "risky.py": "def run(expr):\n    return eval(expr)\n",
        "auth/login.py": "def login():\n    return True\n",
    }
    report = run_migration_dry_run(repo, _policy())
    by_path = {a.path: a for a in report.assessments}
    assert report.total_files == 3
    assert by_path["clean.py"].tier == RiskTier.SAFE_AUTO_MIGRATE
    assert by_path["risky.py"].tier == RiskTier.DYNAMIC_RISKY
    assert by_path["auth/login.py"].tier == RiskTier.NEEDS_HUMAN_REVIEW
    assert report.safe_count == 1
    assert report.risky_count == 1
    assert report.review_count == 1


def test_find_untested_symbols_and_backfill_stub():
    sources = {
        "billing.py": (
            "def calc(x):\n    return x\n\n"
            "def format_usd(x):\n    return f'${x:.2f}'\n"
        )
    }
    tests = {"test_billing.py": "from billing import calc\n\ndef test_calc():\n    assert calc(1) == 1\n"}

    untested = find_untested_symbols(sources, tests)
    assert untested == {"billing.py": ["format_usd"]}

    stub = build_backfill_test_stub("billing", untested["billing.py"])
    assert "def test_format_usd_backfill():" in stub
    assert "pytest.mark.skip" in stub


def test_run_migration_workflow_passes_first_attempt():
    def proposer(files, rules, attempt, last_tb):
        assert attempt == 0
        assert last_tb is None
        return {"app.py": "def double(x):\n    return x + x\n"}

    state = run_migration_workflow(
        repo_files=_base_repo(),
        policy=_policy(max_retries=2),
        proposer_fn=proposer,
        active_scope_name="app-scope",
        prefer_docker=False,
    )
    assert state.final_status == "PASSED"
    assert state.retry_count == 0
    assert state.sandbox_result is not None and state.sandbox_result.passed is True
    assert state.gate_decision is not None and state.gate_decision.conclusion == "success"


def test_run_migration_workflow_self_heals_on_retry():
    seen_tracebacks = []

    def flaky_proposer(files, rules, attempt, last_tb):
        seen_tracebacks.append(last_tb)
        if attempt == 0:
            # Introduce a bug on first attempt.
            return {"app.py": "def double(x):\n    return x * 3\n"}
        # Fix bug on retry after receiving traceback.
        return {"app.py": "def double(x):\n    return x + x\n"}

    state = run_migration_workflow(
        repo_files=_base_repo(),
        policy=_policy(max_retries=3),
        proposer_fn=flaky_proposer,
        active_scope_name="app-scope",
        prefer_docker=False,
    )
    assert state.final_status == "PASSED"
    assert state.retry_count == 1
    assert seen_tracebacks[0] is None
    assert seen_tracebacks[1] is not None and ("assert 9 == 6" in seen_tracebacks[1] or "AssertionError" in seen_tracebacks[1])
    assert state.gate_decision is not None and state.gate_decision.receipt.retry_count == 1


def test_run_migration_workflow_exhausts_max_retries():
    def always_bad(files, rules, attempt, last_tb):
        return {"app.py": "def double(x):\n    return x * 99\n"}

    state = run_migration_workflow(
        repo_files=_base_repo(),
        policy=_policy(max_retries=2),
        proposer_fn=always_bad,
        active_scope_name="app-scope",
        prefer_docker=False,
    )
    assert state.final_status == "FAILED_MAX_RETRIES"
    assert state.retry_count == 2
    assert state.gate_decision is not None
    assert state.gate_decision.conclusion == "failure"


def test_run_migration_workflow_blocked_by_no_fly_zone():
    def sneaky_proposer(files, rules, attempt, last_tb):
        return {"auth/login.py": "def bypass():\n    return True\n"}

    state = run_migration_workflow(
        repo_files=_base_repo(),
        policy=_policy(max_retries=2),
        proposer_fn=sneaky_proposer,
        active_scope_name="app-scope",
        prefer_docker=False,
    )
    assert state.final_status == "BLOCKED_BY_GUARDRAIL"
    assert state.retry_count == 0
    assert state.sandbox_result is None
    assert state.gate_decision is not None
    assert state.gate_decision.conclusion == "failure"
    assert "auth/login.py" in state.gate_decision.receipt.no_fly_hits
