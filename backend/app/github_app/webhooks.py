"""GitHub App webhook signature verification and event parsing."""

from __future__ import annotations

import hashlib
import hmac
import re
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

SUPPORTED_PR_ACTIONS = frozenset({"opened", "synchronize", "reopened", "labeled"})
_AGENT_COMMAND_RE = re.compile(r"(?:^|\s)@agent\s+([a-zA-Z0-9][a-zA-Z0-9_-]*)(?:[ \t]+([^\r\n]+))?")


class ParsedWebhookEvent(BaseModel):
    """Normalized metadata extracted from a supported GitHub webhook payload."""

    event_type: str
    action: Optional[str] = None
    repo_full_name: str
    pr_number: Optional[int] = None
    branch: Optional[str] = None
    head_sha: Optional[str] = None
    labels: List[str] = Field(default_factory=list)
    sender: Optional[str] = None
    command: Optional[str] = None
    command_args: Optional[str] = None
    raw_comment: Optional[str] = None


def verify_github_signature(
    payload: bytes,
    signature_header: Optional[str],
    secret: str,
) -> bool:
    """Verify a GitHub webhook HMAC-SHA256 signature in constant time.

    Expects ``signature_header`` in the format ``sha256=<hex-digest>``.
    Returns ``False`` if the secret is empty, the header is missing, or the
    digest does not match.
    """
    if not secret or not signature_header:
        return False
    if not signature_header.startswith("sha256="):
        return False

    expected = "sha256=" + hmac.new(
        secret.encode("utf-8"),
        payload,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature_header.strip())


def _extract_agent_command(body: str) -> tuple[Optional[str], Optional[str]]:
    """Extract the first ``@agent <command> [args]`` directive from comment text."""
    match = _AGENT_COMMAND_RE.search(body)
    if not match:
        return None, None
    command = match.group(1).lower()
    args = match.group(2).strip() if match.group(2) else None
    return command, args


def _extract_label_names(items: Any) -> List[str]:
    if not isinstance(items, list):
        return []
    names: List[str] = []
    for item in items:
        if isinstance(item, dict) and isinstance(item.get("name"), str):
            names.append(item["name"])
        elif isinstance(item, str):
            names.append(item)
    return names


def parse_webhook_event(
    event_type: str,
    payload: Dict[str, Any],
) -> Optional[ParsedWebhookEvent]:
    """Parse supported GitHub webhook events into a ``ParsedWebhookEvent``.

    Supported events:
    - ``pull_request`` with action in ``opened``, ``synchronize``, ``reopened``, ``labeled``
    - ``issue_comment`` (``created`` action) containing or attached to an issue/PR

    Returns ``None`` for unsupported event types or unhandled actions.
    """
    repo_obj = payload.get("repository") or {}
    repo_full_name = repo_obj.get("full_name", "")
    sender_obj = payload.get("sender") or {}
    sender = sender_obj.get("login")
    action = payload.get("action")

    if event_type == "pull_request":
        if action not in SUPPORTED_PR_ACTIONS:
            return None
        pr = payload.get("pull_request") or {}
        head = pr.get("head") or {}
        labels = _extract_label_names(pr.get("labels"))
        pr_number = payload.get("number") or pr.get("number")
        return ParsedWebhookEvent(
            event_type=event_type,
            action=action,
            repo_full_name=repo_full_name,
            pr_number=pr_number,
            branch=head.get("ref"),
            head_sha=head.get("sha"),
            labels=labels,
            sender=sender,
        )

    if event_type == "issue_comment":
        if action not in (None, "created"):
            return None
        issue = payload.get("issue") or {}
        comment = payload.get("comment") or {}
        body = comment.get("body") or ""
        command, command_args = _extract_agent_command(body)
        labels = _extract_label_names(issue.get("labels"))
        return ParsedWebhookEvent(
            event_type=event_type,
            action=action,
            repo_full_name=repo_full_name,
            pr_number=issue.get("number"),
            labels=labels,
            sender=sender or (comment.get("user") or {}).get("login"),
            command=command,
            command_args=command_args,
            raw_comment=body or None,
        )

    return None
