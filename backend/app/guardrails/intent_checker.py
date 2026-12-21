"""Intent-to-Diff drift checker solving the 'same file, wrong edit' problem."""

from __future__ import annotations

import difflib
import re
from typing import Any, Callable, Dict, List, Literal, Optional, Set, Tuple

from pydantic import BaseModel, Field

from .policy_engine import Severity

IntentBackend = Literal["deterministic-heuristic", "llm-judge"]

_STOPWORDS = frozenset(
    {
        "the", "and", "for", "with", "that", "this", "from", "into", "only",
        "your", "our", "add", "update", "change", "edit", "fix", "make", "use",
        "new", "old", "file", "files", "code", "function", "method", "class",
        "return", "def", "import", "const", "let", "var", "true", "false",
        "none", "null", "self", "cls", "not", "are", "was", "were", "has", "have",
    }
)

_SENSITIVE_DOMAIN_TOKENS = frozenset(
    {
        "auth", "password", "passwd", "secret", "token", "credential",
        "payment", "billing", "stripe", "credit", "eval", "exec",
        "subprocess", "os.system", "chmod", "chown", "pickle", "yaml.load",
    }
)

_TOKEN_RE = re.compile(r"[a-zA-Z_][a-zA-Z0-9_.]*")


class IntentDriftFinding(BaseModel):
    """A single intent-to-diff drift warning or blocking finding."""

    path: str
    symbol: Optional[str] = None
    severity: Severity = Severity.WARNING
    reason: str
    added_tokens: List[str] = Field(default_factory=list)


class IntentCheckResult(BaseModel):
    """Result of checking whether code diffs align with the stated task intent."""

    aligned: bool
    alignment_score: float = Field(ge=0.0, le=1.0)
    intent: str
    findings: List[IntentDriftFinding] = Field(default_factory=list)
    backend: IntentBackend = "deterministic-heuristic"


IntentJudgeFn = Callable[[str, List[Any]], Tuple[float, List[IntentDriftFinding]]]


def _extract_keywords(text: str) -> Set[str]:
    tokens: Set[str] = set()
    for match in _TOKEN_RE.findall(text.lower()):
        # Split snake_case and keep full dotted token as well.
        if "." in match:
            tokens.add(match)
        for part in match.replace(".", "_").split("_"):
            if len(part) >= 3 and part not in _STOPWORDS:
                tokens.add(part)
    return tokens


def _added_lines_from_diff(before_source: str, after_source: str) -> List[str]:
    before_lines = before_source.splitlines()
    after_lines = after_source.splitlines()
    added: List[str] = []
    for line in difflib.unified_diff(before_lines, after_lines, lineterm=""):
        if line.startswith("+") and not line.startswith("+++"):
            added.append(line[1:])
    return added


def _find_sensitive_tokens(text: str, intent_lower: str) -> List[str]:
    lower = text.lower()
    hits: List[str] = []
    for token in sorted(_SENSITIVE_DOMAIN_TOKENS):
        if token in lower and token not in intent_lower:
            hits.append(token)
    return hits


def check_intent_alignment(
    intent: str,
    file_diffs: List[Any],
    judge_fn: Optional[IntentJudgeFn] = None,
    min_score: float = 0.25,
) -> IntentCheckResult:
    """Evaluate whether *file_diffs* align with the declared task *intent*.

    Each item in *file_diffs* may be a ``FileDiff`` Pydantic model or a dict
    with ``path``, ``before_source``, and ``after_source`` keys.
    """
    intent_clean = intent.strip()
    if not intent_clean or not file_diffs:
        return IntentCheckResult(
            aligned=True,
            alignment_score=1.0,
            intent=intent_clean,
            findings=[],
            backend="llm-judge" if judge_fn is not None else "deterministic-heuristic",
        )

    if judge_fn is not None:
        raw_score, findings = judge_fn(intent_clean, file_diffs)
        score = max(0.0, min(1.0, round(float(raw_score), 3)))
        has_error = any(f.severity == Severity.ERROR for f in findings)
        return IntentCheckResult(
            aligned=(score >= min_score and not has_error),
            alignment_score=score,
            intent=intent_clean,
            findings=findings,
            backend="llm-judge",
        )

    intent_lower = intent_clean.lower()
    intent_keywords = _extract_keywords(intent_clean)
    findings: List[IntentDriftFinding] = []
    overlap_ratios: List[float] = []
    penalty = 0.0

    for item in file_diffs:
        if isinstance(item, dict):
            path = str(item.get("path", ""))
            before_src = str(item.get("before_source", ""))
            after_src = str(item.get("after_source", ""))
        else:
            path = str(getattr(item, "path", ""))
            before_src = str(getattr(item, "before_source", ""))
            after_src = str(getattr(item, "after_source", ""))

        added_lines = _added_lines_from_diff(before_src, after_src)
        if not added_lines:
            continue

        added_text = "\n".join(added_lines)
        added_keywords = _extract_keywords(added_text)

        if intent_keywords and added_keywords:
            overlap = intent_keywords & added_keywords
            ratio = len(overlap) / max(1, len(intent_keywords))
            overlap_ratios.append(min(1.0, ratio))
            if not overlap:
                findings.append(
                    IntentDriftFinding(
                        path=path,
                        symbol=None,
                        severity=Severity.WARNING,
                        reason=(
                            f"Added lines in '{path}' share zero keywords with "
                            f"declared intent '{intent_clean}'."
                        ),
                        added_tokens=sorted(added_keywords)[:10],
                    )
                )

        sensitive_hits = _find_sensitive_tokens(added_text, intent_lower)
        if sensitive_hits:
            penalty += 0.35 * len(sensitive_hits)
            findings.append(
                IntentDriftFinding(
                    path=path,
                    symbol=None,
                    severity=Severity.ERROR,
                    reason=(
                        f"Suspicious unrelated domain token(s) introduced in '{path}': "
                        f"{', '.join(sensitive_hits)} (not mentioned in intent)."
                    ),
                    added_tokens=sensitive_hits,
                )
            )

    base_score = (sum(overlap_ratios) / len(overlap_ratios)) if overlap_ratios else 1.0
    final_score = max(0.0, min(1.0, round(base_score - penalty, 3)))
    has_error = any(f.severity == Severity.ERROR for f in findings)

    return IntentCheckResult(
        aligned=(final_score >= min_score and not has_error),
        alignment_score=final_score,
        intent=intent_clean,
        findings=findings,
        backend="deterministic-heuristic",
    )
