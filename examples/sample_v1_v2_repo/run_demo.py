"""Runnable end-to-end Phase 3 demo: V1 -> V2 autonomous migration workflow."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Dict, List, Optional

DEMO_DIR = Path(__file__).resolve().parent
REPO_ROOT = DEMO_DIR.parents[1]
BACKEND_DIR = REPO_ROOT / "backend"

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import AgentPolicy, GuardrailsConfig, MigrationRule, ScopeRule
from app.graph import find_untested_symbols, run_migration_workflow
from app.sandbox import TestVector

V2_BILLING_SOURCE = '''"""Sample billing module migrated cleanly to V2 (Decimal arithmetic)."""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_EVEN


def legacy_calculate_tax(amount: float, rate: float) -> float:
    """Compute tax rounded to 2 decimal places (V2 Decimal implementation)."""
    if amount < 0 or rate < 0:
        raise ValueError("amount and rate must be non-negative")
    result = (Decimal(str(amount)) * Decimal(str(rate))).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_EVEN
    )
    return float(result)


def format_currency(amount: float) -> str:
    """Format an amount as USD string (intentionally untested for backfill demo)."""
    return f"${amount:,.2f}"
'''


def load_demo_files() -> Dict[str, str]:
    files: Dict[str, str] = {}
    for name in ("billing.py", "dynamic_plugin.py", "checkout.py", "test_billing.py"):
        files[name] = (DEMO_DIR / name).read_text(encoding="utf-8")
    return files


def v1_to_v2_proposer(
    files: Dict[str, str],
    rules: List[MigrationRule],
    attempt: int,
    last_traceback: Optional[str],
) -> Dict[str, str]:
    """Deterministic proposer migrating billing.py to V2 Decimal arithmetic."""
    _ = (rules, attempt, last_traceback)
    return {"billing.py": V2_BILLING_SOURCE}


def main() -> None:
    repo_files = load_demo_files()
    policy = AgentPolicy(
        version="1.0",
        no_fly_zones=["auth/**", ".env*", "Dockerfile", ".github/workflows/**"],
        allowed_scopes=[
            ScopeRule(
                name="billing-v2-migration",
                allowed_paths=["billing.py"],
                allowed_symbols=["legacy_calculate_tax"],
                intent="Migrate billing tax calculation from V1 float to V2 Decimal",
            )
        ],
        migration_rules=[
            MigrationRule(
                name="billing_decimal_v2",
                source_pattern="billing.py",
                target_pattern="billing.py",
                file_globs=["billing.py"],
                description="Upgrade tax math to Decimal ROUND_HALF_EVEN",
            )
        ],
        guardrails=GuardrailsConfig(max_retries=3, require_approval_receipt=False),
    )

    source_only = {k: v for k, v in repo_files.items() if not k.startswith("test_")}
    tests_only = {k: v for k, v in repo_files.items() if k.startswith("test_")}
    untested = find_untested_symbols(source_only, tests_only)

    vectors = [
        TestVector(name="standard_8pct", args=[100.0, 0.08]),
        TestVector(name="retail_10pct", args=[49.99, 0.1]),
        TestVector(name="zero_amount", args=[0.0, 0.07]),
        TestVector(name="negative_raises", args=[-10.0, 0.05]),
    ]

    state = run_migration_workflow(
        repo_files=repo_files,
        policy=policy,
        proposer_fn=v1_to_v2_proposer,
        active_scope_name="billing-v2-migration",
        prefer_docker=False,
        differential_target=("billing.py", "legacy_calculate_tax", vectors),
    )

    print("=== Dry-Run Risk Tiering ===")
    if state.dry_run:
        for item in state.dry_run.assessments:
            print(f"- {item.path}: {item.tier.value} ({'; '.join(item.reasons)})")

    print("\n=== Untested Symbols (Backfill Discovery) ===")
    for path, syms in untested.items():
        print(f"- {path}: {', '.join(syms)}")

    print("\n=== Workflow Summary ===")
    print(f"- Orchestrator Backend: {state.orchestrator_backend}")
    print(f"- Final Status: {state.final_status}")
    print(f"- Retries Used: {state.retry_count}")
    if state.sandbox_result:
        print(
            f"- Sandbox Pytest: {'PASSED' if state.sandbox_result.passed else 'FAILED'} "
            f"({state.sandbox_result.backend}, {state.sandbox_result.duration_seconds:.3f}s)"
        )
    if state.differential_result:
        print(
            f"- Differential Equivalence: {state.differential_result.matched_vectors}/"
            f"{state.differential_result.total_vectors} matched "
            f"(equivalent={state.differential_result.equivalent})"
        )

    print("\n=== PR Verification Receipt ===")
    if state.gate_decision:
        print(state.gate_decision.markdown_summary)


if __name__ == "__main__":
    main()
