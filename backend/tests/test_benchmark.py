"""Unit tests for the deterministic guardrail benchmark harness."""

from __future__ import annotations

import json

from app.benchmark import render_benchmark_scorecard, run_guardrail_benchmark
from app.cli import main as cli_main


def test_guardrail_benchmark_achieves_perfect_scorecard():
    report = run_guardrail_benchmark()
    assert report.total_cases >= 10
    assert report.passed_cases == report.total_cases
    assert report.catch_rate_pct == 100.0
    assert report.false_positive_rate_pct == 0.0

    scorecard = render_benchmark_scorecard(report)
    assert "Guardrail Benchmark Scorecard" in scorecard
    assert "100.0%" in scorecard


def test_cli_benchmark_json_output(capsys):
    rc = cli_main(["benchmark", "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["catch_rate_pct"] == 100.0
    assert payload["false_positive_rate_pct"] == 0.0
