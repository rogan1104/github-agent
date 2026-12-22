"""Unified developer CLI for GitHub Agent (stdlib argparse)."""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path
from typing import Dict, List, Optional

from .audit_log import DEFAULT_AUDIT_LOG_PATH, summarize_audit_history
from .benchmark import render_benchmark_scorecard, run_guardrail_benchmark
from .config import load_policy
from .github_app.merge_gate import EvaluationRequest, evaluate_pull_request
from .graph.dry_run import run_migration_dry_run
from .graph.test_backfill import find_untested_symbols
from .guardrails.policy_engine import evaluate_changed_files
from .guardrails.policy_validator import validate_policy
from .hooks import install_pre_commit_hook, uninstall_pre_commit_hook


def _load_python_files(directory: Path) -> Dict[str, str]:
    files: Dict[str, str] = {}
    for py_path in sorted(directory.rglob("*.py")):
        if "__pycache__" in py_path.parts or ".pytest_cache" in py_path.parts:
            continue
        rel = py_path.relative_to(directory).as_posix()
        files[rel] = py_path.read_text(encoding="utf-8")
    return files


def _cmd_check(args: argparse.Namespace) -> int:
    policy = load_policy(args.policy)
    changed_files = [f.strip() for f in args.files.split(",") if f.strip()]
    result = evaluate_changed_files(
        changed_files=changed_files,
        policy=policy,
        active_scope_name=args.scope,
        has_no_fly_override=args.override_no_fly,
    )

    if args.json:
        payload = {
            "passed": result.passed,
            "checked_files": result.checked_files,
            "no_fly_hits": result.no_fly_hits,
            "out_of_scope_hits": result.out_of_scope_hits,
            "violations": [
                {
                    "kind": v.kind,
                    "path": v.path,
                    "rule": v.rule,
                    "message": v.message,
                    "severity": v.severity.value,
                }
                for v in result.violations
            ],
        }
        print(json.dumps(payload, indent=2))
    else:
        status = "PASS" if result.passed else "BLOCKED"
        print(f"Policy Check: {status} ({len(result.checked_files)} file(s) checked)")
        for v in result.violations:
            print(f"  [{v.severity.value.upper()}] {v.kind} ({v.path}): {v.message}")

    return 0 if result.passed else 1


def _cmd_dry_run(args: argparse.Namespace) -> int:
    policy = load_policy(args.policy)
    target_dir = Path(args.dir)
    if not target_dir.is_dir():
        print(f"Error: directory not found: {target_dir}", file=sys.stderr)
        return 2

    repo_files = _load_python_files(target_dir)
    report = run_migration_dry_run(repo_files, policy)

    source_only = {
        k: v for k, v in repo_files.items() if not Path(k).name.startswith("test_")
    }
    tests_only = {
        k: v for k, v in repo_files.items() if Path(k).name.startswith("test_")
    }
    untested = find_untested_symbols(source_only, tests_only)

    if args.json:
        print(
            json.dumps(
                {
                    "report": report.model_dump(),
                    "untested_symbols": untested,
                },
                indent=2,
            )
        )
    else:
        print(
            f"Migration Dry-Run: {report.total_files} file(s) "
            f"(safe={report.safe_count}, review={report.review_count}, risky={report.risky_count})"
        )
        for item in report.assessments:
            print(f"  - {item.path}: {item.tier.value} ({'; '.join(item.reasons)})")
        if untested:
            print("Untested Symbols:")
            for path, syms in untested.items():
                print(f"  - {path}: {', '.join(syms)}")
    return 0


def _cmd_receipt(args: argparse.Namespace) -> int:
    policy = load_policy(args.policy)
    req_path = Path(args.request)
    raw = json.loads(req_path.read_text(encoding="utf-8"))
    req = EvaluationRequest.model_validate(raw)
    decision = evaluate_pull_request(req, policy)
    print(decision.markdown_summary)
    return 0 if decision.conclusion == "success" else 1


def _cmd_demo(_: argparse.Namespace) -> int:
    demo_script = (
        Path(__file__).resolve().parents[2]
        / "examples"
        / "sample_v1_v2_repo"
        / "run_demo.py"
    )
    if not demo_script.is_file():
        print(f"Demo script not found: {demo_script}", file=sys.stderr)
        return 2
    spec = importlib.util.spec_from_file_location("github_agent_demo", demo_script)
    if spec is None or spec.loader is None:
        print("Failed to load demo script.", file=sys.stderr)
        return 2
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.main()
    return 0


def _cmd_install_hook(args: argparse.Namespace) -> int:
    try:
        hook_path = install_pre_commit_hook(
            repo_root=args.repo,
            policy_path=args.policy,
            force=args.force,
        )
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(f"Installed GitHub Agent pre-commit hook at {hook_path}")
    return 0


def _cmd_uninstall_hook(args: argparse.Namespace) -> int:
    removed = uninstall_pre_commit_hook(repo_root=args.repo)
    if removed:
        print("Removed GitHub Agent managed pre-commit hook.")
        return 0
    print("No managed GitHub Agent pre-commit hook found (nothing removed).")
    return 0


def _cmd_audit(args: argparse.Namespace) -> int:
    summary = summarize_audit_history(log_path=args.log, limit=args.limit)
    if args.json:
        print(json.dumps(summary.model_dump(), indent=2))
        return 0
    print(
        f"Audit Summary: {summary.total_runs} run(s) "
        f"(pass={summary.pass_count}, blocked={summary.blocked_count}, "
        f"pass_rate={summary.pass_rate_pct:.1f}%, avg_scope_match={summary.avg_scope_match_pct:.1f}%)"
    )
    if summary.top_violation_kinds:
        print("Top Violations:")
        for kind, count in summary.top_violation_kinds.items():
            print(f"  - {kind}: {count}")
    return 0


def _cmd_validate_policy(args: argparse.Namespace) -> int:
    policy = load_policy(args.policy)
    report = validate_policy(policy)
    if args.json:
        print(json.dumps(report.model_dump(), indent=2))
    else:
        status = "VALID" if report.valid else "INVALID"
        print(
            f"Policy Validation: {status} "
            f"(errors={report.error_count}, warnings={report.warning_count})"
        )
        for issue in report.issues:
            print(
                f"  [{issue.severity.upper()}] {issue.code} ({issue.location}): {issue.message}"
            )
    if not report.valid:
        return 1
    if args.strict and report.warning_count > 0:
        return 1
    return 0


def _cmd_benchmark(args: argparse.Namespace) -> int:
    report = run_guardrail_benchmark()
    if args.json:
        print(json.dumps(report.model_dump(), indent=2))
    else:
        print(render_benchmark_scorecard(report))
    return 0 if report.passed_cases == report.total_cases else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="github-agent",
        description="GitHub Agent — deterministic PR guardrails & migration CLI",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser("check", help="Evaluate changed files against policy")
    p_check.add_argument("--policy", required=True, help="Path to agent-policy.yml")
    p_check.add_argument("--files", required=True, help="Comma-separated changed file paths")
    p_check.add_argument("--scope", default=None, help="Active scope name")
    p_check.add_argument("--override-no-fly", action="store_true", help="Apply No-Fly override")
    p_check.add_argument("--json", action="store_true", help="Output strict JSON")
    p_check.set_defaults(func=_cmd_check)

    p_dry = sub.add_parser("dry-run", help="Run read-only migration risk tiering")
    p_dry.add_argument("--policy", required=True, help="Path to agent-policy.yml")
    p_dry.add_argument("--dir", required=True, help="Directory to scan")
    p_dry.add_argument("--json", action="store_true", help="Output strict JSON")
    p_dry.set_defaults(func=_cmd_dry_run)

    p_rec = sub.add_parser("receipt", help="Render PR Verification Receipt from JSON request")
    p_rec.add_argument("--policy", required=True, help="Path to agent-policy.yml")
    p_rec.add_argument("--request", required=True, help="Path to EvaluationRequest JSON file")
    p_rec.set_defaults(func=_cmd_receipt)

    p_demo = sub.add_parser("demo", help="Run end-to-end V1-to-V2 migration demo")
    p_demo.set_defaults(func=_cmd_demo)

    p_inst = sub.add_parser("install-hook", help="Install managed git pre-commit hook")
    p_inst.add_argument("--repo", default=".", help="Path to git repository root")
    p_inst.add_argument("--policy", required=True, help="Path to agent-policy.yml")
    p_inst.add_argument("--force", action="store_true", help="Overwrite existing unmanaged hook")
    p_inst.set_defaults(func=_cmd_install_hook)

    p_uninst = sub.add_parser("uninstall-hook", help="Remove managed git pre-commit hook")
    p_uninst.add_argument("--repo", default=".", help="Path to git repository root")
    p_uninst.set_defaults(func=_cmd_uninstall_hook)

    p_audit = sub.add_parser("audit", help="Show JSONL guardrail audit summary")
    p_audit.add_argument("--log", default=str(DEFAULT_AUDIT_LOG_PATH), help="Path to audit JSONL file")
    p_audit.add_argument("--limit", type=int, default=20, help="Max recent entries to summarize")
    p_audit.add_argument("--json", action="store_true", help="Output strict JSON")
    p_audit.set_defaults(func=_cmd_audit)

    p_val = sub.add_parser("validate-policy", help="Validate agent-policy.yml semantics")
    p_val.add_argument("--policy", required=True, help="Path to agent-policy.yml")
    p_val.add_argument("--strict", action="store_true", help="Fail (exit 1) on warnings too")
    p_val.add_argument("--json", action="store_true", help="Output strict JSON")
    p_val.set_defaults(func=_cmd_validate_policy)

    p_bench = sub.add_parser("benchmark", help="Run deterministic guardrail benchmark scorecard")
    p_bench.add_argument("--json", action="store_true", help="Output strict JSON")
    p_bench.set_defaults(func=_cmd_benchmark)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
