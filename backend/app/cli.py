"""Unified developer CLI for GitHub Agent (stdlib argparse)."""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path
from typing import Dict, List, Optional

from .config import load_policy
from .github_app.merge_gate import EvaluationRequest, evaluate_pull_request
from .graph.dry_run import run_migration_dry_run
from .graph.test_backfill import find_untested_symbols
from .guardrails.policy_engine import evaluate_changed_files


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

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
