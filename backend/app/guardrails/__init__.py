"""Guardrails package.

Exports the deterministic policy engine, AST diff checker, caller impact map,
intent drift checker, secret scanner, PR verification receipt, and signed
approval receipt verifier.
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
from .intent_checker import (
    IntentCheckResult,
    IntentDriftFinding,
    IntentJudgeFn,
    check_intent_alignment,
)
from .js_ast_checker import (
    JS_TS_EXTENSIONS,
    diff_modified_js_symbols,
    is_js_ts_file,
    parse_js_symbols,
)
from .policy_engine import (
    PolicyCheckResult,
    PolicyViolation,
    Severity,
    evaluate_changed_files,
    matches_pattern,
    normalize_path,
)
from .policy_validator import (
    PolicyIssue,
    PolicyValidationReport,
    validate_policy,
)
from .receipt import (
    PRVerificationReceipt,
    render_receipt_markdown,
)
from .receipt_verifier import (
    ApprovalReceipt,
    canonical_receipt_payload,
    compute_receipt_signature,
    sign_receipt,
    verify_approval_receipt,
)
from .secret_scanner import (
    SecretFinding,
    scan_diff_for_secrets,
)

__all__ = [
    "ApprovalReceipt",
    "CallerImpactResult",
    "CallerRef",
    "IntentCheckResult",
    "IntentDriftFinding",
    "IntentJudgeFn",
    "JS_TS_EXTENSIONS",
    "PRVerificationReceipt",
    "ParsedFile",
    "PolicyCheckResult",
    "PolicyIssue",
    "PolicyValidationReport",
    "PolicyViolation",
    "SecretFinding",
    "Severity",
    "SymbolDiffResult",
    "SymbolImpact",
    "SymbolInfo",
    "build_caller_impact_map",
    "canonical_receipt_payload",
    "check_intent_alignment",
    "check_symbol_scope",
    "compute_receipt_signature",
    "diff_modified_js_symbols",
    "diff_modified_symbols",
    "evaluate_changed_files",
    "get_parser_backend",
    "is_js_ts_file",
    "matches_pattern",
    "normalize_path",
    "parse_js_symbols",
    "parse_python_symbols",
    "render_receipt_markdown",
    "scan_diff_for_secrets",
    "sign_receipt",
    "validate_policy",
    "verify_approval_receipt",
]
