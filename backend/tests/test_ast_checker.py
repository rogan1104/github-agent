"""Unit tests for AST diff checker, symbol scoping, and caller impact map."""

from __future__ import annotations

from app.guardrails import (
    Severity,
    build_caller_impact_map,
    check_symbol_scope,
    diff_modified_symbols,
    get_parser_backend,
    parse_python_symbols,
)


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
