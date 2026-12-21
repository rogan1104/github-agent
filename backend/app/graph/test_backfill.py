"""Automated Pytest backfill discovery and stub generation."""

from __future__ import annotations

import ast
from typing import Dict, List, Set

from ..guardrails.ast_checker import parse_python_symbols
from ..guardrails.policy_engine import normalize_path


def _collect_referenced_names(test_files: Dict[str, str]) -> Set[str]:
    names: Set[str] = set()
    for content in test_files.values():
        try:
            tree = ast.parse(content)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Name):
                names.add(node.id)
            elif isinstance(node, ast.Attribute):
                names.add(node.attr)
            elif isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    names.add(alias.name)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    names.add(alias.name.split(".")[-1])
    return names


def find_untested_symbols(
    source_files: Dict[str, str],
    test_files: Dict[str, str],
) -> Dict[str, List[str]]:
    """Find functions/methods in *source_files* not referenced in *test_files*."""
    referenced = _collect_referenced_names(test_files)
    untested: Dict[str, List[str]] = {}

    for raw_path in sorted(source_files.keys()):
        norm_path = normalize_path(raw_path)
        if not norm_path.endswith(".py"):
            continue
        parsed = parse_python_symbols(source_files[raw_path])
        if not parsed.syntax_valid:
            continue

        missing: List[str] = []
        for sym in parsed.symbols:
            if sym.kind == "class":
                continue
            if sym.name.startswith("__") and sym.name.endswith("__"):
                continue
            if sym.name not in referenced and sym.qualified_name not in referenced:
                missing.append(sym.qualified_name)

        if missing:
            untested[norm_path] = missing

    return untested


def build_backfill_test_stub(module_name: str, symbol_names: List[str]) -> str:
    """Generate a valid Pytest stub file for *symbol_names* from *module_name*."""
    lines: List[str] = [
        f'"""Auto-generated Pytest backfill stub for {module_name}."""',
        "",
        "import pytest",
        "",
    ]

    for sym in symbol_names:
        safe_name = sym.replace(".", "_").lower()
        lines.extend(
            [
                "",
                '@pytest.mark.skip(reason="Backfill stub: replace with concrete assertions")',
                f"def test_{safe_name}_backfill():",
                f'    """Verify behavior of {module_name}.{sym}."""',
                "    raise NotImplementedError",
            ]
        )

    lines.append("")
    return "\n".join(lines)
