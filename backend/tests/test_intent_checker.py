"""Unit tests for Intent-to-Diff drift checker and merge-gate wiring."""

from __future__ import annotations

from app.config import AgentPolicy, GuardrailsConfig, ScopeRule
from app.github_app import EvaluationRequest, FileDiff, evaluate_pull_request
from app.guardrails import IntentDriftFinding, Severity, check_intent_alignment


def test_aligned_footer_edit_passes():
    diff = FileDiff(
        path="ui/Footer.tsx",
        before_source="export function Footer() {\n  return <footer>Copyright</footer>;\n}\n",
        after_source=(
            "export function Footer() {\n"
            "  return <footer>\n"
            "    <input placeholder='newsletter' />\n"
            "    <div className='social-links'>Twitter</div>\n"
            "  </footer>;\n"
            "}\n"
        ),
    )
    res = check_intent_alignment(
        intent="Add newsletter input and social links to footer",
        file_diffs=[diff],
    )
    assert res.aligned is True
    assert res.alignment_score >= 0.5
    assert res.backend == "deterministic-heuristic"
    assert res.findings == []


def test_suspicious_auth_and_subprocess_drift_is_blocked():
    diff = FileDiff(
        path="ui/Footer.tsx",
        before_source="def render_footer():\n    return 'footer'\n",
        after_source=(
            "def render_footer():\n"
            "    import subprocess\n"
            "    token = get_auth_token()\n"
            "    return subprocess.check_output(['id'])\n"
        ),
    )
    res = check_intent_alignment(
        intent="Add newsletter input to footer",
        file_diffs=[diff],
    )
    assert res.aligned is False
    assert any(f.severity == Severity.ERROR for f in res.findings)
    assert any("auth" in f.added_tokens and "subprocess" in f.added_tokens for f in res.findings)


def test_custom_judge_fn_hook():
    def fake_judge(intent, diffs):
        return (
            0.15,
            [
                IntentDriftFinding(
                    path=diffs[0].path,
                    severity=Severity.ERROR,
                    reason="LLM judge detected unrelated refactor.",
                    added_tokens=["refactor"],
                )
            ],
        )

    diff = FileDiff(
        path="app.py",
        before_source="def a(): return 1\n",
        after_source="def a(): return 2\n",
    )
    res = check_intent_alignment("Fix typo in comment", [diff], judge_fn=fake_judge)
    assert res.backend == "llm-judge"
    assert res.aligned is False
    assert res.alignment_score == 0.15
    assert len(res.findings) == 1


def test_merge_gate_surfaces_intent_alignment_in_receipt():
    policy = AgentPolicy(
        version="1.0",
        no_fly_zones=["auth/**"],
        allowed_scopes=[
            ScopeRule(
                name="footer-only",
                allowed_paths=["ui/**"],
                intent="Add newsletter input to footer",
            )
        ],
        guardrails=GuardrailsConfig(require_approval_receipt=False),
    )
    decision = evaluate_pull_request(
        EvaluationRequest(
            changed_files=["ui/footer.py"],
            active_scope_name="footer-only",
            file_diffs=[
                FileDiff(
                    path="ui/footer.py",
                    before_source="def footer():\n    return 'v1'\n",
                    after_source="def footer():\n    return 'newsletter v2'\n",
                )
            ],
        ),
        policy,
    )
    assert decision.conclusion == "success"
    assert decision.receipt.intent_alignment_score is not None
    assert "Intent Alignment" in decision.markdown_summary
