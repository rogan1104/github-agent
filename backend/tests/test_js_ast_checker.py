"""Unit tests for JS/TS/TSX symbol extraction, diffing, and merge-gate scoping."""

from __future__ import annotations

from app.config import AgentPolicy, GuardrailsConfig, ScopeRule
from app.github_app import EvaluationRequest, FileDiff, evaluate_pull_request
from app.guardrails import diff_modified_js_symbols, parse_js_symbols


def test_parse_js_symbols_extracts_components_arrows_classes_and_imports():
    source = """
import React from "react";
import { Icon } from "./icons";

export function Footer(props: FooterProps) {
  return <footer>{props.text}</footer>;
}

export const Newsletter = (email: string) => {
  return <form>{email}</form>;
};

class Cart {
  items = [];
}
"""
    parsed = parse_js_symbols(source)
    assert parsed.syntax_valid is True
    assert parsed.backend in ("tree-sitter-js", "js-heuristic")
    names = {s.qualified_name for s in parsed.symbols}
    assert names == {"Footer", "Newsletter", "Cart"}
    assert "react" in parsed.imports
    assert "./icons" in parsed.imports


def test_diff_modified_js_symbols_detects_header_change_only():
    before = """
export function Header() {
  return <header>v1</header>;
}

export function Footer() {
  return <footer>v1</footer>;
}
"""
    after = """
export function Header() {
  return <header>v2-modified</header>;
}

export function Footer() {
  return <footer>v1</footer>;
}
"""
    diff = diff_modified_js_symbols(before, after)
    assert [s.qualified_name for s in diff.modified] == ["Header"]
    assert [s.qualified_name for s in diff.unchanged] == ["Footer"]
    assert diff.added == []
    assert diff.removed == []


def test_merge_gate_blocks_tsx_ast_scope_drift():
    policy = AgentPolicy(
        version="1.0",
        no_fly_zones=["auth/**"],
        allowed_scopes=[
            ScopeRule(
                name="footer-only",
                allowed_paths=["components/**"],
                allowed_symbols=["Footer"],
                intent="Update Footer component",
            )
        ],
        guardrails=GuardrailsConfig(require_approval_receipt=False),
    )
    decision = evaluate_pull_request(
        EvaluationRequest(
            changed_files=["components/Layout.tsx"],
            active_scope_name="footer-only",
            file_diffs=[
                FileDiff(
                    path="components/Layout.tsx",
                    before_source=(
                        "export function Header() {\n  return <header>old</header>;\n}\n\n"
                        "export function Footer() {\n  return <footer>old</footer>;\n}\n"
                    ),
                    after_source=(
                        "export function Header() {\n  return <header>hacked</header>;\n}\n\n"
                        "export function Footer() {\n  return <footer>old</footer>;\n}\n"
                    ),
                )
            ],
        ),
        policy,
    )
    assert decision.conclusion == "failure"
    assert decision.receipt.overall_status == "BLOCKED"
    assert decision.receipt.ast_drift_count == 1
    assert any(v.kind == "ast_scope_drift" for v in decision.receipt.violations)
