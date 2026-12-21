"""Autonomous V1-to-V2 migration state machine (LangGraph or deterministic FSM)."""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel, Field

from ..config import AgentPolicy, MigrationRule
from ..github_app.merge_gate import (
    EvaluationRequest,
    FileDiff,
    MergeGateDecision,
    evaluate_pull_request,
)
from ..guardrails.policy_engine import normalize_path
from ..sandbox.differential_tester import (
    DifferentialTestResult,
    TestVector,
    run_differential_test,
)
from ..sandbox.docker_runner import SandboxRunResult, run_pytest_in_sandbox
from .dry_run import DryRunReport, run_migration_dry_run

FinalStatus = Literal[
    "PASSED",
    "FAILED_MAX_RETRIES",
    "BLOCKED_BY_GUARDRAIL",
    "NO_CHANGES",
]
OrchestratorBackend = Literal["langgraph", "deterministic-fsm"]

ProposerFn = Callable[
    [Dict[str, str], List[MigrationRule], int, Optional[str]],
    Dict[str, str],
]

_LANGGRAPH_AVAILABLE = False
try:
    from langgraph.graph import END, StateGraph  # type: ignore[import-not-found]

    _LANGGRAPH_AVAILABLE = True
except ImportError:
    END = None  # type: ignore[assignment]
    StateGraph = None  # type: ignore[assignment]


class MigrationState(BaseModel):
    """State snapshot for the autonomous migration workflow."""

    files: Dict[str, str] = Field(default_factory=dict)
    dry_run: Optional[DryRunReport] = None
    proposed_diffs: List[FileDiff] = Field(default_factory=list)
    retry_count: int = Field(default=0, ge=0)
    max_retries: int = Field(default=3, ge=0)
    sandbox_result: Optional[SandboxRunResult] = None
    differential_result: Optional[DifferentialTestResult] = None
    gate_decision: Optional[MergeGateDecision] = None
    final_status: FinalStatus = "NO_CHANGES"
    last_traceback: Optional[str] = None
    orchestrator_backend: OrchestratorBackend = "deterministic-fsm"


def get_orchestrator_backend() -> OrchestratorBackend:
    """Return the active workflow orchestrator backend."""
    return "langgraph" if _LANGGRAPH_AVAILABLE else "deterministic-fsm"


def _compute_diffs(
    before_files: Dict[str, str],
    after_files: Dict[str, str],
) -> tuple[List[str], List[FileDiff]]:
    changed_paths: List[str] = []
    diffs: List[FileDiff] = []

    all_keys = sorted(set(before_files.keys()) | set(after_files.keys()))
    for raw_key in all_keys:
        norm_key = normalize_path(raw_key)
        before_val = before_files.get(raw_key, "")
        after_val = after_files.get(raw_key, "")
        if before_val != after_val:
            changed_paths.append(norm_key)
            diffs.append(
                FileDiff(path=norm_key, before_source=before_val, after_source=after_val)
            )
    return changed_paths, diffs


def run_migration_workflow(
    repo_files: Dict[str, str],
    policy: AgentPolicy,
    proposer_fn: ProposerFn,
    active_scope_name: Optional[str] = None,
    has_no_fly_override: bool = False,
    test_args: Optional[List[str]] = None,
    prefer_docker: bool = True,
    timeout_seconds: int = 30,
    differential_target: Optional[Tuple[str, str, List[TestVector]]] = None,
) -> MigrationState:
    """Execute the deterministic migration state machine.

    Graph transitions:
    ``PLAN_DRY_RUN -> APPLY_EDIT -> VERIFY_AST_GUARDRAILS -> RUN_TESTS``
    (looping back to ``APPLY_EDIT`` with ``last_traceback`` up to ``max_retries``
    if sandbox/differential checks fail) ``-> FINALIZE_RECEIPT``.
    """
    baseline_files = {normalize_path(k): v for k, v in repo_files.items()}
    max_retries = policy.guardrails.max_retries
    backend = get_orchestrator_backend()

    # Mutable workflow context shared across node functions.
    ctx: Dict[str, Any] = {
        "state": MigrationState(
            files=dict(baseline_files),
            max_retries=max_retries,
            orchestrator_backend=backend,
        ),
        "changed_paths": [],
        "attempt_index": 0,
        "next_route": "continue",
    }

    def plan_dry_run() -> None:
        state: MigrationState = ctx["state"]
        state.dry_run = run_migration_dry_run(baseline_files, policy)

    def apply_edit() -> None:
        state: MigrationState = ctx["state"]
        proposed = proposer_fn(
            dict(baseline_files),
            list(policy.migration_rules),
            ctx["attempt_index"],
            state.last_traceback,
        )
        normalized_proposed = {normalize_path(k): v for k, v in proposed.items()}
        merged = dict(baseline_files)
        merged.update(normalized_proposed)

        changed_paths, diffs = _compute_diffs(baseline_files, merged)
        state.files = merged
        state.proposed_diffs = diffs
        ctx["changed_paths"] = changed_paths

        if not changed_paths:
            state.final_status = "NO_CHANGES"
            ctx["next_route"] = "finalize"
        else:
            ctx["next_route"] = "verify"

    def verify_ast_guardrails() -> None:
        state: MigrationState = ctx["state"]
        decision = evaluate_pull_request(
            EvaluationRequest(
                changed_files=ctx["changed_paths"],
                active_scope_name=active_scope_name,
                has_no_fly_override=has_no_fly_override,
                file_diffs=state.proposed_diffs,
                repo_files=state.files,
                test_status="NOT_RUN",
                retry_count=state.retry_count,
            ),
            policy,
        )
        state.gate_decision = decision
        if decision.conclusion == "failure":
            state.final_status = "BLOCKED_BY_GUARDRAIL"
            ctx["next_route"] = "finalize"
        else:
            ctx["next_route"] = "test"

    def run_tests() -> None:
        state: MigrationState = ctx["state"]
        sandbox_res = run_pytest_in_sandbox(
            repo_files=state.files,
            test_args=test_args,
            timeout_seconds=timeout_seconds,
            prefer_docker=prefer_docker,
        )
        state.sandbox_result = sandbox_res

        diff_res: Optional[DifferentialTestResult] = None
        if differential_target is not None:
            target_file, func_name, vectors = differential_target
            norm_target = normalize_path(target_file)
            v1_src = baseline_files.get(norm_target, "")
            v2_src = state.files.get(norm_target, "")
            diff_res = run_differential_test(
                v1_source=v1_src,
                v2_source=v2_src,
                function_name=func_name,
                vectors=vectors,
                timeout_seconds=min(timeout_seconds, 15),
            )
            state.differential_result = diff_res

        tests_ok = sandbox_res.passed and (diff_res is None or diff_res.equivalent)
        if tests_ok:
            state.final_status = "PASSED"
            state.last_traceback = None
            ctx["next_route"] = "finalize"
            return

        failure_parts: List[str] = []
        if not sandbox_res.passed:
            tb = (sandbox_res.stdout + "\n" + sandbox_res.stderr).strip()
            failure_parts.append(tb or f"pytest exited with code {sandbox_res.exit_code}")
        if diff_res is not None and not diff_res.equivalent:
            mismatch_lines = [
                f"{m.name}: v1={m.v1_output!r} vs v2={m.v2_output!r} ({m.error})"
                for m in diff_res.mismatches
            ]
            failure_parts.append("Differential mismatch:\n" + "\n".join(mismatch_lines))
        state.last_traceback = "\n\n".join(failure_parts)

        if state.retry_count < state.max_retries:
            state.retry_count += 1
            ctx["attempt_index"] += 1
            ctx["next_route"] = "retry"
        else:
            state.final_status = "FAILED_MAX_RETRIES"
            ctx["next_route"] = "finalize"

    def finalize_receipt() -> None:
        state: MigrationState = ctx["state"]
        if state.final_status == "NO_CHANGES":
            state.gate_decision = evaluate_pull_request(
                EvaluationRequest(
                    changed_files=[],
                    active_scope_name=active_scope_name,
                    has_no_fly_override=has_no_fly_override,
                    test_status="NOT_RUN",
                    retry_count=state.retry_count,
                ),
                policy,
            )
            return

        if state.final_status == "BLOCKED_BY_GUARDRAIL":
            return

        test_status: Literal["NOT_RUN", "PASSED", "FAILED"] = (
            "PASSED" if state.final_status == "PASSED" else "FAILED"
        )
        state.gate_decision = evaluate_pull_request(
            EvaluationRequest(
                changed_files=ctx["changed_paths"],
                active_scope_name=active_scope_name,
                has_no_fly_override=has_no_fly_override,
                file_diffs=state.proposed_diffs,
                repo_files=state.files,
                test_status=test_status,
                retry_count=state.retry_count,
            ),
            policy,
        )

    if _LANGGRAPH_AVAILABLE:
        graph = StateGraph(dict)

        def _node_wrap(fn: Callable[[], None]) -> Callable[[Dict[str, Any]], Dict[str, Any]]:
            def _inner(_: Dict[str, Any]) -> Dict[str, Any]:
                fn()
                return {"route": ctx["next_route"]}

            return _inner

        graph.add_node("PLAN_DRY_RUN", _node_wrap(plan_dry_run))
        graph.add_node("APPLY_EDIT", _node_wrap(apply_edit))
        graph.add_node("VERIFY_AST_GUARDRAILS", _node_wrap(verify_ast_guardrails))
        graph.add_node("RUN_TESTS", _node_wrap(run_tests))
        graph.add_node("FINALIZE_RECEIPT", _node_wrap(finalize_receipt))

        graph.set_entry_point("PLAN_DRY_RUN")
        graph.add_edge("PLAN_DRY_RUN", "APPLY_EDIT")
        graph.add_conditional_edges(
            "APPLY_EDIT",
            lambda s: s["route"],
            {"verify": "VERIFY_AST_GUARDRAILS", "finalize": "FINALIZE_RECEIPT"},
        )
        graph.add_conditional_edges(
            "VERIFY_AST_GUARDRAILS",
            lambda s: s["route"],
            {"test": "RUN_TESTS", "finalize": "FINALIZE_RECEIPT"},
        )
        graph.add_conditional_edges(
            "RUN_TESTS",
            lambda s: s["route"],
            {"retry": "APPLY_EDIT", "finalize": "FINALIZE_RECEIPT"},
        )
        graph.add_edge("FINALIZE_RECEIPT", END)
        compiled = graph.compile()
        compiled.invoke({"route": "continue"})
        return ctx["state"]

    # Deterministic FSM fallback mirroring the exact StateGraph transitions.
    plan_dry_run()
    while True:
        apply_edit()
        if ctx["next_route"] == "finalize":
            break
        verify_ast_guardrails()
        if ctx["next_route"] == "finalize":
            break
        run_tests()
        if ctx["next_route"] == "finalize":
            break
    finalize_receipt()
    return ctx["state"]
