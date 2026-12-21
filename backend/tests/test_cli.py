"""Unit tests for the unified developer CLI and Guardrail Dashboard renderer."""

from __future__ import annotations

import json
from pathlib import Path

from app.cli import main as cli_main
from app.config import load_policy
from app.dashboard import render_dashboard_html

REPO_ROOT = Path(__file__).resolve().parents[2]
POLICY_PATH = REPO_ROOT / "agent-policy.example.yml"
DEMO_DIR = REPO_ROOT / "examples" / "sample_v1_v2_repo"


def test_cli_check_pass_and_blocked_and_json(capsys):
    rc_pass = cli_main(
        ["check", "--policy", str(POLICY_PATH), "--files", "examples/footer.tsx", "--scope", "footer-only"]
    )
    assert rc_pass == 0
    assert "Policy Check: PASS" in capsys.readouterr().out

    rc_block = cli_main(
        ["check", "--policy", str(POLICY_PATH), "--files", "auth/login.py", "--json"]
    )
    assert rc_block == 1
    data = json.loads(capsys.readouterr().out)
    assert data["passed"] is False
    assert data["no_fly_hits"] == ["auth/login.py"]


def test_cli_dry_run_on_sample_repo(tmp_path, capsys):
    single_rule_policy = tmp_path / "policy.yml"
    single_rule_policy.write_text(
        'version: "1.0"\n'
        "no_fly_zones:\n"
        '  - "auth/**"\n'
        "migration_rules:\n"
        '  - name: "billing_v2"\n'
        '    source_pattern: "billing.py"\n'
        '    target_pattern: "billing.py"\n'
        '    file_globs: ["billing.py"]\n',
        encoding="utf-8",
    )
    rc = cli_main(
        ["dry-run", "--policy", str(single_rule_policy), "--dir", str(DEMO_DIR), "--json"]
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    tiers = {item["path"]: item["tier"] for item in payload["report"]["assessments"]}
    assert tiers["billing.py"] == "SAFE_AUTO_MIGRATE"
    assert tiers["dynamic_plugin.py"] == "DYNAMIC_RISKY"
    assert "billing.py" in payload["untested_symbols"]


def test_cli_receipt_renders_markdown(tmp_path, capsys):
    req_file = tmp_path / "req.json"
    req_file.write_text(
        json.dumps(
            {
                "changed_files": ["examples/footer.tsx"],
                "active_scope_name": "footer-only",
            }
        ),
        encoding="utf-8",
    )
    rc = cli_main(["receipt", "--policy", str(POLICY_PATH), "--request", str(req_file)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "PR Verification Receipt" in out
    assert "PASS" in out


def test_render_dashboard_html_contains_policy_and_tester():
    policy = load_policy(POLICY_PATH)
    html_out = render_dashboard_html(policy)
    assert "GitHub Agent — Guardrail Dashboard" in html_out
    assert "auth/**" in html_out
    assert "footer-only" in html_out
    assert "Live Guardrail Tester" in html_out
    assert "/guardrails/evaluate" in html_out
