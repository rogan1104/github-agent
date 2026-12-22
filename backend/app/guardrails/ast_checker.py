"""AST diff checker, symbol-level scope locking, and caller impact tracing.

Uses Tree-sitter (`tree-sitter` + `tree-sitter-python`) when installed, with a
deterministic Python stdlib `ast` fallback so guardrails operate consistently
even in environments without native Tree-sitter wheels.
"""

from __future__ import annotations

import ast
import hashlib
from typing import Dict, List, Literal, Optional, Set, Tuple, Union

from pydantic import BaseModel, Field

from .policy_engine import PolicyViolation, Severity

ParserBackend = Literal["tree-sitter", "stdlib-ast", "tree-sitter-js", "js-heuristic"]
SymbolKind = Literal["function", "async_function", "class", "method"]
CallerUsage = Literal["import", "call", "reference"]

# Detect optional Tree-sitter Python support once at import time.
_TREE_SITTER_AVAILABLE = False
try:
    import tree_sitter  # type: ignore[import-not-found]
    import tree_sitter_python  # type: ignore[import-not-found]

    _TREE_SITTER_AVAILABLE = True
except ImportError:
    tree_sitter = None  # type: ignore[assignment]
    tree_sitter_python = None  # type: ignore[assignment]


def get_parser_backend() -> ParserBackend:
    """Return the active parser backend name."""
    return "tree-sitter" if _TREE_SITTER_AVAILABLE else "stdlib-ast"


# ---------------------------------------------------------------------------
# Pydantic Models
# ---------------------------------------------------------------------------


class SymbolInfo(BaseModel):
    """Normalized representation of a Python symbol extracted from source."""

    name: str
    qualified_name: str
    kind: SymbolKind
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    signature: str
    body_hash: str


class ParsedFile(BaseModel):
    """Result of parsing a single Python source file."""

    symbols: List[SymbolInfo] = Field(default_factory=list)
    imports: List[str] = Field(default_factory=list)
    syntax_valid: bool = True
    syntax_error: Optional[str] = None
    backend: ParserBackend = "stdlib-ast"


class SymbolDiffResult(BaseModel):
    """Symbol-level diff between before and after Python source."""

    added: List[SymbolInfo] = Field(default_factory=list)
    removed: List[SymbolInfo] = Field(default_factory=list)
    modified: List[SymbolInfo] = Field(default_factory=list)
    unchanged: List[SymbolInfo] = Field(default_factory=list)
    syntax_valid: bool = True
    syntax_error: Optional[str] = None
    backend: ParserBackend = "stdlib-ast"


class CallerRef(BaseModel):
    """A single downstream reference to a modified symbol."""

    file: str
    line: int = Field(ge=1)
    usage: CallerUsage
    snippet: str


class SymbolImpact(BaseModel):
    """All downstream callers referencing one modified symbol."""

    symbol: str
    source_file: str
    callers: List[CallerRef] = Field(default_factory=list)


class CallerImpactResult(BaseModel):
    """Aggregated caller blast-radius report across repository files."""

    impacts: List[SymbolImpact] = Field(default_factory=list)
    affected_files: List[str] = Field(default_factory=list)
    total_affected_files: int = Field(default=0, ge=0)
    backend: ParserBackend = "stdlib-ast"


# ---------------------------------------------------------------------------
# Hashing & Normalization Helpers
# ---------------------------------------------------------------------------


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _normalize_whitespace(source_segment: str) -> str:
    """Collapse indentation-independent trailing spaces and blank lines."""
    lines = [line.strip() for line in source_segment.splitlines() if line.strip()]
    return "\n".join(lines)


def _format_func_signature_ast(node: Union[ast.FunctionDef, ast.AsyncFunctionDef]) -> str:
    """Build a normalized parameter signature string from an AST function node."""
    args = node.args
    parts: List[str] = []

    posonly = list(getattr(args, "posonlyargs", []))
    regular = list(args.args)
    all_pos = posonly + regular
    defaults_offset = len(all_pos) - len(args.defaults)

    for idx, arg in enumerate(all_pos):
        label = arg.arg
        if idx >= defaults_offset:
            label = f"{label}=..."
        parts.append(label)
        if posonly and idx == len(posonly) - 1:
            parts.append("/")

    if args.vararg is not None:
        parts.append(f"*{args.vararg.arg}")
    elif args.kwonlyargs:
        parts.append("*")

    for arg, default in zip(args.kwonlyargs, args.kw_defaults):
        label = arg.arg if default is None else f"{arg.arg}=..."
        parts.append(label)

    if args.kwarg is not None:
        parts.append(f"**{args.kwarg.arg}")

    return f"({', '.join(parts)})"


def _format_class_signature_ast(node: ast.ClassDef) -> str:
    bases = [ast.dump(base, include_attributes=False) for base in node.bases]
    return f"({', '.join(bases)})"


def _class_own_body_digest_ast(node: ast.ClassDef) -> str:
    """Hash class structure without inlining nested method/class bodies.

    This ensures modifying ``MyClass.method`` flags ``MyClass.method`` as
    modified without creating a duplicate modification on ``MyClass`` itself,
    while still detecting changes to bases, decorators, attributes, docstrings,
    or member names.
    """
    skeleton: List[str] = [
        f"name={node.name}",
        f"bases={','.join(ast.dump(b, include_attributes=False) for b in node.bases)}",
        f"keywords={','.join(ast.dump(k, include_attributes=False) for k in node.keywords)}",
        f"decorators={','.join(ast.dump(d, include_attributes=False) for d in node.decorator_list)}",
    ]
    for stmt in node.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        skeleton.append(f"stmt:{ast.dump(stmt, include_attributes=False)}")
    return _sha256_text("\n".join(skeleton))


def _function_body_digest_ast(node: Union[ast.FunctionDef, ast.AsyncFunctionDef]) -> str:
    return _sha256_text(ast.dump(node, include_attributes=False))


# ---------------------------------------------------------------------------
# Stdlib AST Parser
# ---------------------------------------------------------------------------


def _parse_with_stdlib_ast(source: str) -> ParsedFile:
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        msg = f"Line {exc.lineno}: {exc.msg}" if exc.lineno else str(exc.msg)
        return ParsedFile(
            symbols=[],
            imports=[],
            syntax_valid=False,
            syntax_error=msg,
            backend="stdlib-ast",
        )

    symbols: List[SymbolInfo] = []
    imports: List[str] = []

    def _visit_imports(node: ast.AST) -> None:
        for child in ast.walk(node):
            if isinstance(child, ast.Import):
                for alias in child.names:
                    if alias.name not in imports:
                        imports.append(alias.name)
            elif isinstance(child, ast.ImportFrom):
                module = child.module or ""
                for alias in child.names:
                    full = f"{module}.{alias.name}" if module else alias.name
                    if full not in imports:
                        imports.append(full)

    def _visit_body(stmts: List[ast.stmt], scope_prefix: List[str], in_class: bool) -> None:
        for stmt in stmts:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if in_class:
                    kind: SymbolKind = "method"
                elif isinstance(stmt, ast.AsyncFunctionDef):
                    kind = "async_function"
                else:
                    kind = "function"
                qname = ".".join(scope_prefix + [stmt.name]) if scope_prefix else stmt.name
                symbols.append(
                    SymbolInfo(
                        name=stmt.name,
                        qualified_name=qname,
                        kind=kind,
                        start_line=stmt.lineno,
                        end_line=getattr(stmt, "end_lineno", stmt.lineno) or stmt.lineno,
                        signature=_format_func_signature_ast(stmt),
                        body_hash=_function_body_digest_ast(stmt),
                    )
                )
            elif isinstance(stmt, ast.ClassDef):
                qname = ".".join(scope_prefix + [stmt.name]) if scope_prefix else stmt.name
                symbols.append(
                    SymbolInfo(
                        name=stmt.name,
                        qualified_name=qname,
                        kind="class",
                        start_line=stmt.lineno,
                        end_line=getattr(stmt, "end_lineno", stmt.lineno) or stmt.lineno,
                        signature=_format_class_signature_ast(stmt),
                        body_hash=_class_own_body_digest_ast(stmt),
                    )
                )
                _visit_body(stmt.body, scope_prefix + [stmt.name], in_class=True)

    _visit_imports(tree)
    _visit_body(tree.body, [], in_class=False)

    return ParsedFile(
        symbols=symbols,
        imports=imports,
        syntax_valid=True,
        syntax_error=None,
        backend="stdlib-ast",
    )


# ---------------------------------------------------------------------------
# Optional Tree-sitter Parser
# ---------------------------------------------------------------------------


def _ts_node_text(node: object, source_bytes: bytes) -> str:
    start = getattr(node, "start_byte")
    end = getattr(node, "end_byte")
    return source_bytes[start:end].decode("utf-8", errors="replace")


def _ts_format_params(func_node: object, source_bytes: bytes) -> str:
    params_node = func_node.child_by_field_name("parameters")  # type: ignore[attr-defined]
    if params_node is None:
        return "()"
    raw = _ts_node_text(params_node, source_bytes).strip()
    if raw.startswith("(") and raw.endswith(")"):
        inner = raw[1:-1].strip()
    else:
        inner = raw
    if not inner:
        return "()"
    parts: List[str] = []
    for item in inner.split(","):
        token = item.strip()
        if not token:
            continue
        if "=" in token:
            name_part = token.split("=", 1)[0].split(":", 1)[0].strip()
            parts.append(f"{name_part}=...")
        else:
            name_part = token.split(":", 1)[0].strip()
            parts.append(name_part)
    return f"({', '.join(parts)})"


def _parse_with_tree_sitter(source: str) -> ParsedFile:
    lang = tree_sitter.Language(tree_sitter_python.language())
    parser = tree_sitter.Parser(lang)
    source_bytes = source.encode("utf-8")
    tree = parser.parse(source_bytes)
    root = tree.root_node

    if root.has_error:
        return ParsedFile(
            symbols=[],
            imports=[],
            syntax_valid=False,
            syntax_error="Tree-sitter detected a syntax error in Python source.",
            backend="tree-sitter",
        )

    symbols: List[SymbolInfo] = []
    imports: List[str] = []

    def _collect_imports(node: object) -> None:
        node_type = getattr(node, "type")
        if node_type in ("import_statement", "import_from_statement"):
            text = _normalize_whitespace(_ts_node_text(node, source_bytes))
            if text and text not in imports:
                imports.append(text)
            return
        for child in getattr(node, "children", []):
            _collect_imports(child)

    def _visit_block(nodes: List[object], scope_prefix: List[str], in_class: bool) -> None:
        for node in nodes:
            target = node
            decorators_text = ""
            if getattr(node, "type") == "decorated_definition":
                deco_parts = [
                    _normalize_whitespace(_ts_node_text(ch, source_bytes))
                    for ch in getattr(node, "children", [])
                    if getattr(ch, "type") == "decorator"
                ]
                decorators_text = "\n".join(deco_parts)
                definition = node.child_by_field_name("definition")  # type: ignore[attr-defined]
                if definition is None:
                    continue
                target = definition

            ntype = getattr(target, "type")
            if ntype == "function_definition":
                name_node = target.child_by_field_name("name")  # type: ignore[attr-defined]
                if name_node is None:
                    continue
                name = _ts_node_text(name_node, source_bytes)
                raw_header = _ts_node_text(target, source_bytes).lstrip()
                is_async = raw_header.startswith("async ")
                if in_class:
                    kind: SymbolKind = "method"
                elif is_async:
                    kind = "async_function"
                else:
                    kind = "function"
                qname = ".".join(scope_prefix + [name]) if scope_prefix else name
                body_text = _normalize_whitespace(_ts_node_text(target, source_bytes))
                digest_input = f"{decorators_text}\n{body_text}" if decorators_text else body_text
                symbols.append(
                    SymbolInfo(
                        name=name,
                        qualified_name=qname,
                        kind=kind,
                        start_line=getattr(node, "start_point")[0] + 1,
                        end_line=getattr(node, "end_point")[0] + 1,
                        signature=_ts_format_params(target, source_bytes),
                        body_hash=_sha256_text(digest_input),
                    )
                )
            elif ntype == "class_definition":
                name_node = target.child_by_field_name("name")  # type: ignore[attr-defined]
                if name_node is None:
                    continue
                name = _ts_node_text(name_node, source_bytes)
                supers_node = target.child_by_field_name("superclasses")  # type: ignore[attr-defined]
                signature = _ts_node_text(supers_node, source_bytes).strip() if supers_node else "()"
                qname = ".".join(scope_prefix + [name]) if scope_prefix else name
                body_node = target.child_by_field_name("body")  # type: ignore[attr-defined]
                skeleton: List[str] = [f"name={name}", f"sig={signature}", f"deco={decorators_text}"]
                body_children: List[object] = list(getattr(body_node, "children", [])) if body_node else []
                for ch in body_children:
                    ct = getattr(ch, "type")
                    if ct in ("function_definition", "class_definition", "decorated_definition"):
                        continue
                    text = _normalize_whitespace(_ts_node_text(ch, source_bytes))
                    if text:
                        skeleton.append(f"stmt:{text}")
                symbols.append(
                    SymbolInfo(
                        name=name,
                        qualified_name=qname,
                        kind="class",
                        start_line=getattr(node, "start_point")[0] + 1,
                        end_line=getattr(node, "end_point")[0] + 1,
                        signature=signature,
                        body_hash=_sha256_text("\n".join(skeleton)),
                    )
                )
                _visit_block(body_children, scope_prefix + [name], in_class=True)

    _collect_imports(root)
    _visit_block(list(getattr(root, "children", [])), [], in_class=False)

    return ParsedFile(
        symbols=symbols,
        imports=imports,
        syntax_valid=True,
        syntax_error=None,
        backend="tree-sitter",
    )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def parse_python_symbols(source: str) -> ParsedFile:
    """Parse Python source into normalized symbols, imports, and syntax status."""
    if _TREE_SITTER_AVAILABLE:
        return _parse_with_tree_sitter(source)
    return _parse_with_stdlib_ast(source)


def diff_modified_symbols(before_source: str, after_source: str) -> SymbolDiffResult:
    """Compare symbols between *before_source* and *after_source*.

    Only symbols whose normalized ``body_hash``, ``signature``, or ``kind``
    changed are placed in ``modified``. Whitespace-only or comment-only edits
    under the stdlib AST backend remain in ``unchanged``.
    """
    before = parse_python_symbols(before_source)
    after = parse_python_symbols(after_source)
    backend = after.backend

    if not before.syntax_valid or not after.syntax_valid:
        error_parts: List[str] = []
        if not before.syntax_valid:
            error_parts.append(f"before: {before.syntax_error}")
        if not after.syntax_valid:
            error_parts.append(f"after: {after.syntax_error}")
        return SymbolDiffResult(
            syntax_valid=False,
            syntax_error="; ".join(error_parts),
            backend=backend,
        )

    before_map: Dict[str, SymbolInfo] = {sym.qualified_name: sym for sym in before.symbols}
    after_map: Dict[str, SymbolInfo] = {sym.qualified_name: sym for sym in after.symbols}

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
        backend=backend,
    )


def check_symbol_scope(
    diff: SymbolDiffResult,
    allowed_symbols: List[str],
    file_path: str,
) -> List[PolicyViolation]:
    """Verify every added, modified, or removed symbol is inside *allowed_symbols*.

    When *allowed_symbols* is empty, symbol-level locking is disabled and no
    violations are returned.
    """
    if not allowed_symbols:
        return []

    allowed_set = set(allowed_symbols)
    violations: List[PolicyViolation] = []

    changed: List[Tuple[str, SymbolInfo]] = (
        [("added", sym) for sym in diff.added]
        + [("modified", sym) for sym in diff.modified]
        + [("removed", sym) for sym in diff.removed]
    )

    for change_kind, sym in changed:
        if sym.qualified_name in allowed_set or sym.name in allowed_set:
            continue
        allowed_display = ", ".join(sorted(allowed_set))
        violations.append(
            PolicyViolation(
                kind="ast_scope_drift",
                path=file_path,
                rule=f"ast_scope:{file_path}",
                message=(
                    f"Symbol '{sym.qualified_name}' ({sym.kind}) was {change_kind} in {file_path}, "
                    f"which is outside allowed_symbols [{allowed_display}]."
                ),
                severity=Severity.ERROR,
            )
        )

    return violations


def _scan_file_references(source: str, target_names: Set[str]) -> Dict[str, List[Tuple[int, CallerUsage, str]]]:
    """Scan a single Python source string for imports, calls, and references."""
    refs: Dict[str, List[Tuple[int, CallerUsage, str]]] = {name: [] for name in target_names}
    if not target_names:
        return refs

    try:
        tree = ast.parse(source)
    except SyntaxError:
        return refs

    lines = source.splitlines()

    def _snippet(lineno: int) -> str:
        if 1 <= lineno <= len(lines):
            return lines[lineno - 1].strip()
        return ""

    # Track exact (name, line, usage) to avoid duplicate call + Name entries.
    seen: Set[Tuple[str, int, CallerUsage]] = set()

    def _record(name: str, lineno: int, usage: CallerUsage) -> None:
        key = (name, lineno, usage)
        if key in seen:
            return
        seen.add(key)
        refs[name].append((lineno, usage, _snippet(lineno)))

    call_name_nodes: Set[int] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name in target_names:
                    _record(alias.name, node.lineno, "import")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                leaf = alias.name.split(".")[-1]
                if leaf in target_names:
                    _record(leaf, node.lineno, "import")
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in target_names:
                call_name_nodes.add(id(func))
                _record(func.id, node.lineno, "call")
            elif isinstance(func, ast.Attribute) and func.attr in target_names:
                call_name_nodes.add(id(func))
                _record(func.attr, node.lineno, "call")

    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and id(node) not in call_name_nodes:
            if node.id in target_names:
                _record(node.id, node.lineno, "reference")
        elif isinstance(node, ast.Attribute) and id(node) not in call_name_nodes:
            if node.attr in target_names:
                _record(node.attr, node.lineno, "reference")

    return refs


def build_caller_impact_map(
    repo_files: Dict[str, str],
    modified_symbols: Dict[str, List[str]],
) -> CallerImpactResult:
    """Trace downstream Python imports and call sites for modified symbols.

    Args:
        repo_files: Mapping of repository file paths to Python source text.
        modified_symbols: Mapping of source file path to modified symbol names
            (simple or qualified, e.g. ``"billing.py": ["calculate_tax"]``).
    """
    impacts: List[SymbolImpact] = []
    affected_file_set: Set[str] = set()

    # Pre-collect all simple leaf names we need to search for across repo_files.
    symbol_lookup: List[Tuple[str, str, str]] = []  # (source_file, original_symbol, leaf_name)
    all_leaf_names: Set[str] = set()

    for source_file, symbols in modified_symbols.items():
        for sym in symbols:
            leaf = sym.split(".")[-1]
            symbol_lookup.append((source_file, sym, leaf))
            all_leaf_names.add(leaf)

    # Scan each Python file once for all target leaf names.
    per_file_refs: Dict[str, Dict[str, List[Tuple[int, CallerUsage, str]]]] = {}
    for file_path, content in repo_files.items():
        if not file_path.endswith(".py"):
            continue
        per_file_refs[file_path] = _scan_file_references(content, all_leaf_names)

    for source_file, orig_symbol, leaf_name in symbol_lookup:
        callers: List[CallerRef] = []
        for file_path, refs_by_name in sorted(per_file_refs.items()):
            if file_path == source_file:
                continue
            hits = refs_by_name.get(leaf_name, [])
            if not hits:
                continue
            for lineno, usage, snippet in sorted(hits, key=lambda item: (item[0], item[1])):
                callers.append(CallerRef(file=file_path, line=lineno, usage=usage, snippet=snippet))
                affected_file_set.add(file_path)
        impacts.append(SymbolImpact(symbol=orig_symbol, source_file=source_file, callers=callers))

    affected_files = sorted(affected_file_set)
    return CallerImpactResult(
        impacts=impacts,
        affected_files=affected_files,
        total_affected_files=len(affected_files),
        backend=get_parser_backend(),
    )
