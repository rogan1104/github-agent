"""Guardrails package.

Exports the deterministic policy engine, AST diff checker, caller impact map,
and PR verification receipt primitives.
"""

from .ast_checker import (
    CallerImpactResult,
    CallerRef,
    ParsedFile,
    SymbolDiffResult,
    SymbolImpact,
    SymbolInfo,
    build_caller_impact_map,
    check_symbol_scope,
    diff_modified_symbols,
    get_parser_backend,
    parse_python_symbols,
)
from .policy_engine import (
    PolicyCheckResult,
    PolicyViolation,
    Severity,
    evaluate_changed_files,
    matches_pattern,
    normalize_path,
)
from .receipt import (
    PRVerificationReceipt,
    render_receipt_markdown,
)

__all__ = [
    "CallerImpactResult",
    "CallerRef",
    "PRVerificationReceipt",
    "ParsedFile",
    "PolicyCheckResult",
    "PolicyViolation",
    "Severity",
    "SymbolDiffResult",
    "SymbolImpact",
    "SymbolInfo",
    "build_caller_impact_map",
    "check_symbol_scope",
    "diff_modified_symbols",
    "evaluate_changed_files",
    "get_parser_backend",
    "matches_pattern",
    "normalize_path",
    "parse_python_symbols",
    "render_receipt_markdown",
]
