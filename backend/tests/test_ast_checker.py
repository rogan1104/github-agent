"""Unit tests for AST diff checker, symbol scoping, and caller impact map."""

from __future__ import annotations

import pytest

from app.config import AgentPolicy, GuardrailsConfig, ScopeRule
from app.github_app import EvaluationRequest, FileDiff, evaluate_pull_request
from app.guardrails import (
    Severity,
    build_caller_impact_map,
    check_symbol_scope,
    diff_modified_symbols,
    get_parser_backend,
    parse_python_symbols,
)
from app.guardrails import ast_checker


def test_parse_python_symbols_extracts_functions_classes_methods_and_imports():
    source = """
import os
from math import sqrt

def greet(name: str, excited: bool = False) -> str:
    return f"hi {name}"

async def fetch(url: str) -> bytes:
    return b""

class Service:
    version = 1

    def run(self, task_id: int) -> bool:
        return True
"""
    parsed = parse_python_symbols(source)
    assert parsed.syntax_valid is True
    assert parsed.syntax_error is None
    assert parsed.backend in ("tree-sitter", "stdlib-ast")
    assert parsed.backend == get_parser_backend()

    by_qname = {s.qualified_name: s for s in parsed.symbols}
    assert set(by_qname.keys()) == {"greet", "fetch", "Service", "Service.run"}
    assert by_qname["greet"].kind == "function"
    assert by_qname["greet"].signature == "(name, excited=...)"
    assert by_qname["fetch"].kind == "async_function"
    assert by_qname["Service"].kind == "class"
    assert by_qname["Service.run"].kind == "method"
    assert "os" in parsed.imports
    assert "math.sqrt" in parsed.imports


def test_parse_python_symbols_reports_syntax_error():
    parsed = parse_python_symbols("def broken(:\n    pass\n")
    assert parsed.syntax_valid is False
    assert parsed.syntax_error is not None
    assert parsed.symbols == []


def test_diff_modified_symbols_detects_real_changes_and_ignores_formatting():
    before = """
def header():
    return "v1-header"

def footer():
    return "v1-footer"

def unchanged(a, b):
    return a + b
"""
    after = """
def header():
    return "v1-header"

def footer():
    return "v2-footer"

def unchanged( a ,  b ):
    # comment added only
    return a + b
"""
    diff = diff_modified_symbols(before, after)
    assert diff.syntax_valid is True
    assert [s.qualified_name for s in diff.modified] == ["footer"]
    assert [s.qualified_name for s in diff.added] == []
    assert [s.qualified_name for s in diff.removed] == []
    assert sorted(s.qualified_name for s in diff.unchanged) == ["header", "unchanged"]


def test_diff_modified_symbols_detects_added_removed_and_method_change():
    before = """
class Layout:
    def render_header(self):
        return "h1"

    def old_helper(self):
        return 0
"""
    after = """
class Layout:
    def render_header(self):
        return "h2"

    def new_helper(self):
        return 1
"""
    diff = diff_modified_symbols(before, after)
    assert diff.syntax_valid is True
    assert [s.qualified_name for s in diff.modified] == ["Layout.render_header"]
    assert [s.qualified_name for s in diff.added] == ["Layout.new_helper"]
    assert [s.qualified_name for s in diff.removed] == ["Layout.old_helper"]


def test_diff_modified_symbols_handles_syntax_error():
    diff = diff_modified_symbols("def ok():\n    return 1\n", "def bad(:\n    return 1\n")
    assert diff.syntax_valid is False
    assert diff.syntax_error is not None
    assert "after:" in diff.syntax_error


def test_check_symbol_scope_blocks_disallowed_symbol_edits():
    before = """
def header():
    return "h"

def footer():
    return "f"
"""
    after = """
def header():
    return "h-modified"

def footer():
    return "f-modified"
"""
    diff = diff_modified_symbols(before, after)
    violations = check_symbol_scope(diff, allowed_symbols=["footer"], file_path="ui/layout.py")
    assert len(violations) == 1
    assert violations[0].kind == "ast_scope_drift"
    assert violations[0].severity == Severity.ERROR
    assert "header" in violations[0].message


def test_check_symbol_scope_allows_all_when_list_empty():
    before = "def a():\n    return 1\n"
    after = "def a():\n    return 2\n"
    diff = diff_modified_symbols(before, after)
    assert check_symbol_scope(diff, allowed_symbols=[], file_path="mod.py") == []


def test_build_caller_impact_map_traces_imports_and_calls_across_files():
    repo_files = {
        "billing/tax.py": (
            "def compute_tax(amount):\n"
            "    return amount * 0.1\n"
        ),
        "api/checkout.py": (
            "from billing.tax import compute_tax\n\n"
            "def checkout(total):\n"
            "    return total + compute_tax(total)\n"
        ),
        "jobs/invoice.py": (
            "import billing.tax as tax\n\n"
            "def run(total):\n"
            "    return tax.compute_tax(total)\n"
        ),
        "utils/strings.py": (
            "def slugify(text):\n"
            "    return text.lower()\n"
        ),
    }

    impact = build_caller_impact_map(repo_files, {"billing/tax.py": ["compute_tax"]})
    assert impact.total_affected_files == 2
    assert impact.affected_files == ["api/checkout.py", "jobs/invoice.py"]
    assert len(impact.impacts) == 1
    callers = impact.impacts[0].callers
    assert any(c.file == "api/checkout.py" and c.usage == "import" for c in callers)
    assert any(c.file == "api/checkout.py" and c.usage == "call" for c in callers)
    assert any(c.file == "jobs/invoice.py" and c.usage == "call" for c in callers)
    assert all(c.file != "billing/tax.py" for c in callers)


# ---------------------------------------------------------------------------
# Dual-backend regression tests: both backends must reach the same decisions
# ---------------------------------------------------------------------------

_HAS_TREE_SITTER = ast_checker._TREE_SITTER_AVAILABLE


@pytest.fixture(
    params=[
        "stdlib-ast",
        pytest.param(
            "tree-sitter",
            marks=pytest.mark.skipif(
                not _HAS_TREE_SITTER, reason="tree-sitter-python is not installed"
            ),
        ),
    ]
)
def backend(request, monkeypatch):
    monkeypatch.setattr(
        ast_checker, "_TREE_SITTER_AVAILABLE", request.param == "tree-sitter"
    )
    assert get_parser_backend() == request.param
    return request.param


def _modified(before: str, after: str) -> list:
    diff = diff_modified_symbols(before, after)
    assert diff.syntax_valid is True
    return [s.qualified_name for s in diff.modified]


def test_dedented_guarded_call_is_blocked(backend):
    before = "def purge(u):\n    if u.admin:\n        log(u)\n        wipe(u)\n"
    after = "def purge(u):\n    if u.admin:\n        log(u)\n    wipe(u)\n"
    assert _modified(before, after) == ["purge"]

    policy = AgentPolicy(
        version="1.0",
        allowed_scopes=[
            ScopeRule(name="s", allowed_paths=["a.py"], allowed_symbols=["other"])
        ],
        guardrails=GuardrailsConfig(require_approval_receipt=False),
    )
    decision = evaluate_pull_request(
        EvaluationRequest(
            changed_files=["a.py"],
            active_scope_name="s",
            file_diffs=[FileDiff(path="a.py", before_source=before, after_source=after)],
        ),
        policy,
    )
    assert decision.conclusion == "failure"
    assert "ast_scope_drift" in [v.kind for v in decision.receipt.violations]
    assert decision.receipt.parser_backend == backend


def test_multiline_string_whitespace_is_a_modification(backend):
    before = 'def f():\n    return """a\n  b"""\n'
    after = 'def f():\n    return """a\n      b"""\n'
    assert _modified(before, after) == ["f"]


@pytest.mark.parametrize(
    "source",
    [
        'print "hi"\n',
        "def f():\n    x = 1\n      y = 2\n",
        "def f():\n",
        "def f(a=1, b): pass\n",
        "x = 1\0\n",
    ],
    ids=["py2-print", "bad-indent", "empty-body", "default-order", "null-byte"],
)
def test_invalid_python_is_rejected(backend, source):
    parsed = parse_python_symbols(source)
    assert parsed.syntax_valid is False
    assert parsed.syntax_error
    assert parsed.backend == backend


def test_comment_and_formatting_edits_are_not_modifications(backend):
    before = "def f(a,b):\n    return a+b\n"
    after = "def f( a, b ):\n    # explain\n\n    return a + b  # sum\n"
    assert _modified(before, after) == []


def test_imports_are_module_names(backend):
    parsed = parse_python_symbols("import os, sys as s\nfrom a.b import c as d\n")
    assert parsed.imports == ["os", "sys", "a.b.c"]


def test_complex_annotated_signature(backend):
    source = (
        "def f(x: Dict[str, int], sep=',', *, "
        "cb: Callable[[int, str], None] = None, **kw): pass\n"
    )
    assert parse_python_symbols(source).symbols[0].signature == "(x, sep=..., *, cb=..., **kw)"


@pytest.mark.skipif(not _HAS_TREE_SITTER, reason="tree-sitter-python is not installed")
def test_backends_return_identical_symbols():
    source = (
        "@deco\ndef f():\n    return 1\n    # trailing comment\n\n"
        "class C:\n    async def m(self):\n        return (\n            1\n        )\n"
    )
    native = ast_checker._parse_with_tree_sitter(source).model_dump(exclude={"backend"})
    fallback = ast_checker._parse_with_stdlib_ast(source).model_dump(exclude={"backend"})
    assert native == fallback
    assert ("f", 2) in ast_checker._ts_index_end_lines(source)
