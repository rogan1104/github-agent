"""Deterministic secret-leak scanner for newly added PR diff lines."""

from __future__ import annotations

import re
from typing import Any, List, Set, Tuple

from pydantic import BaseModel, Field

_SECRET_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github_pat", re.compile(r"\b(?:ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})\b")),
    ("anthropic_api_key", re.compile(r"\bsk-ant-[A-Za-z0-9\-_]{20,}\b")),
    ("openai_api_key", re.compile(r"\bsk-[A-Za-z0-9]{20,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z\-_]{30,}\b")),
    ("private_key_block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
]


class SecretFinding(BaseModel):
    """A masked secret-leak finding on a newly added/changed line."""

    path: str
    rule: str
    line_number: int = Field(ge=1)
    masked_preview: str


def _mask_secret(raw: str) -> str:
    """Return a safe masked preview that never exposes the full secret."""
    if raw.startswith("-----BEGIN "):
        return f"{raw[:18]}****"
    if len(raw) <= 8:
        return "****"
    return f"{raw[:4]}****...{raw[-4:]}"


def scan_diff_for_secrets(file_diffs: List[Any]) -> List[SecretFinding]:
    """Scan newly added/changed lines in *file_diffs* for hardcoded credentials.

    Lines identically present in ``before_source`` are ignored so pre-existing
    lines do not create duplicate findings.
    """
    findings: List[SecretFinding] = []

    for item in file_diffs:
        if isinstance(item, dict):
            path = str(item.get("path", ""))
            before_src = str(item.get("before_source", ""))
            after_src = str(item.get("after_source", ""))
        else:
            path = str(getattr(item, "path", ""))
            before_src = str(getattr(item, "before_source", ""))
            after_src = str(getattr(item, "after_source", ""))

        before_lines: Set[str] = set(before_src.splitlines())
        for line_no, line in enumerate(after_src.splitlines(), start=1):
            if line in before_lines:
                continue
            for rule_name, pattern in _SECRET_PATTERNS:
                match = pattern.search(line)
                if match:
                    findings.append(
                        SecretFinding(
                            path=path,
                            rule=rule_name,
                            line_number=line_no,
                            masked_preview=_mask_secret(match.group(0)),
                        )
                    )
                    break  # Avoid double-reporting the same line with overlapping patterns.

    return findings
