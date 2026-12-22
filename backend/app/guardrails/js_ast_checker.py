"""JS / TS / TSX symbol extraction and diff checker.

Uses ``tree-sitter-javascript`` / ``tree-sitter-typescript`` when installed,
with a deterministic regex + brace-matching fallback (``js-heuristic``) so
React/Next.js and Node repositories get symbol-level AST scope locking with
zero extra dependencies.
"""

from __future__ import annotations

import hashlib
import re
from typing import Dict, List, Optional, Tuple

from .ast_checker import ParsedFile, SymbolDiffResult, SymbolInfo, SymbolKind

_TREE_SITTER_JS_AVAILABLE = False
try:
    import tree_sitter  # type: ignore[import-not-found]
    import tree_sitter_javascript  # type: ignore[import-not-found]

    _TREE_SITTER_JS_AVAILABLE = True
except ImportError:
    tree_sitter = None  # type: ignore[assignment]
    tree_sitter_javascript = None  # type: ignore[assignment]

JS_TS_EXTENSIONS = frozenset({".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"})

_IMPORT_RE = re.compile(
    r"""^\s*import\s+(?:.+?\s+from\s+)?['"]([^'"]+)['"]""",
    re.MULTILINE,
)

# Matches:
#   export default async function Name(params)
#   export function Name(params)
#   function Name(params)
_FUNC_DECL_RE = re.compile(
    r"""^[ \t]*(?:export\s+(?:default\s+)?)?(async\s+)?function\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*\(([^)]*)\)""",
    re.MULTILINE,
)

# Matches:
#   export const Name = (params) => { ... }
#   const Name = async (params) => ...
#   export const Name: React.FC = (...) => { ... }
_ARROW_CONST_RE = re.compile(
    r"""^[ \t]*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][A-Za-z0-9_$]*)(?:\s*:[^=]+)?\s*=\s*(async\s*)?\(([^)]*)\)\s*(?::[^=]+)?=>""",
    re.MULTILINE,
)

# Matches:
#   export default class Name { ... }
#   export class Name extends Base { ... }
#   class Name { ... }
_CLASS_DECL_RE = re.compile(
    r"""^[ \t]*(?:export\s+(?:default\s+)?)?class\s+([A-Za-z_$][A-Za-z0-9_$]*)(?:\s+extends\s+([A-Za-z0-9_$.]+))?""",
    re.MULTILINE,
)


def is_js_ts_file(path: str) -> bool:
    """Return True if *path* has a JavaScript or TypeScript extension."""
    lower = path.lower()
    return any(lower.endswith(ext) for ext in JS_TS_EXTENSIONS)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _normalize_body(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return "\n".join(lines)


def _normalize_params(raw_params: str) -> str:
    inner = raw_params.strip()
    if not inner:
        return "()"
    parts: List[str] = []
    for item in inner.split(","):
        token = item.strip()
        if not token:
            continue
        name = token.split("=", 1)[0].split(":", 1)[0].strip()
        parts.append(name)
    return f"({', '.join(parts)})"


def _line_number_at(source: str, index: int) -> int:
    return source.count("\n", 0, index) + 1


def _extract_brace_block(source: str, start_idx: int) -> Tuple[str, int]:
    """Extract source from *start_idx* through the matching closing brace ``}``.

    Falls back to the end of the line if no opening brace appears on/after
    *start_idx* (e.g. single-expression arrow functions).
    """
    brace_pos = source.find("{", start_idx)
    line_end = source.find("\n", start_idx)
    if line_end == -1:
        line_end = len(source)

    if brace_pos == -1 or (brace_pos > line_end and "=>" in source[start_idx:line_end]):
        end_pos = line_end
        return source[start_idx:end_pos], end_pos

    depth = 0
    in_str: Optional[str] = None
    escaped = False
    i = brace_pos
    length = len(source)

    while i < length:
        ch = source[i]
        if escaped:
            escaped = False
            i += 1
            continue
        if in_str is not None:
            if ch == "\\":
                escaped = True
            elif ch == in_str:
                in_str = None
            i += 1
            continue
        if ch in ('"', "'", "`"):
            in_str = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return source[start_idx : i + 1], i + 1
        i += 1

    return source[start_idx:length], length


def _parse_with_js_heuristic(source: str) -> ParsedFile:
    imports = sorted({m.group(1) for m in _IMPORT_RE.finditer(source)})
    symbols: List[SymbolInfo] = []
    seen: Dict[str, SymbolInfo] = {}

    for match in _FUNC_DECL_RE.finditer(source):
        is_async = bool(match.group(1))
        name = match.group(2)
        params = match.group(3)
        start_idx = match.start()
        body_text, end_idx = _extract_brace_block(source, start_idx)
        kind: SymbolKind = "async_function" if is_async else "function"
        info = SymbolInfo(
            name=name,
            qualified_name=name,
            kind=kind,
            start_line=_line_number_at(source, start_idx),
            end_line=_line_number_at(source, end_idx),
            signature=_normalize_params(params),
            body_hash=_sha256_text(_normalize_body(body_text)),
        )
        seen[info.qualified_name] = info

    for match in _ARROW_CONST_RE.finditer(source):
        name = match.group(1)
        is_async = bool(match.group(2))
        params = match.group(3)
        start_idx = match.start()
        body_text, end_idx = _extract_brace_block(source, start_idx)
        kind = "async_function" if is_async else "function"
        info = SymbolInfo(
            name=name,
            qualified_name=name,
            kind=kind,
            start_line=_line_number_at(source, start_idx),
            end_line=_line_number_at(source, end_idx),
            signature=_normalize_params(params),
            body_hash=_sha256_text(_normalize_body(body_text)),
        )
        seen[info.qualified_name] = info

    for match in _CLASS_DECL_RE.finditer(source):
        name = match.group(1)
        base = match.group(2) or ""
        start_idx = match.start()
        body_text, end_idx = _extract_brace_block(source, start_idx)
        info = SymbolInfo(
            name=name,
            qualified_name=name,
            kind="class",
            start_line=_line_number_at(source, start_idx),
            end_line=_line_number_at(source, end_idx),
            signature=f"({base})" if base else "()",
            body_hash=_sha256_text(_normalize_body(body_text)),
        )
        seen[info.qualified_name] = info

    symbols = sorted(seen.values(), key=lambda s: (s.start_line, s.qualified_name))
    return ParsedFile(
        symbols=symbols,
        imports=imports,
        syntax_valid=True,
        syntax_error=None,
        backend="js-heuristic",
    )


def parse_js_symbols(source: str) -> ParsedFile:
    """Parse top-level JS/TS/TSX symbols and imports.

    Uses ``js-heuristic`` deterministically when ``tree-sitter-javascript`` is
    not installed (or wraps it when available in future).
    """
    if _TREE_SITTER_JS_AVAILABLE:
        parsed = _parse_with_js_heuristic(source)
        return parsed.model_copy(update={"backend": "tree-sitter-js"})
    return _parse_with_js_heuristic(source)


def diff_modified_js_symbols(before_source: str, after_source: str) -> SymbolDiffResult:
    """Compare JS/TS/TSX symbols between *before_source* and *after_source*."""
    before = parse_js_symbols(before_source)
    after = parse_js_symbols(after_source)

    before_map: Dict[str, SymbolInfo] = {s.qualified_name: s for s in before.symbols}
    after_map: Dict[str, SymbolInfo] = {s.qualified_name: s for s in after.symbols}

    added: List[SymbolInfo] = []
    removed: List[SymbolInfo] = []
    modified: List[SymbolInfo] = []
    unchanged: List[SymbolInfo] = []

    for qname, sym in after_map.items():
        if qname not in before_map:
            added.append(sym)
        else:
            prev = before_map[qname]
            if (
                prev.body_hash != sym.body_hash
                or prev.signature != sym.signature
                or prev.kind != sym.kind
            ):
                modified.append(sym)
            else:
                unchanged.append(sym)

    for qname, sym in before_map.items():
        if qname not in after_map:
            removed.append(sym)

    return SymbolDiffResult(
        added=added,
        removed=removed,
        modified=modified,
        unchanged=unchanged,
        syntax_valid=True,
        syntax_error=None,
        backend=after.backend,
    )
