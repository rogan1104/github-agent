"""GitHub App integration package (client, webhooks, and PR merge gate)."""

from .client import CheckConclusion, GitHubClient
from .commands import HELP_MARKDOWN, handle_agent_command
from .merge_gate import (
    EvaluationRequest,
    FileDiff,
    MergeGateDecision,
    evaluate_pull_request,
)
from .webhooks import (
    ParsedWebhookEvent,
    parse_webhook_event,
    verify_github_signature,
)

__all__ = [
    "CheckConclusion",
    "EvaluationRequest",
    "FileDiff",
    "GitHubClient",
    "HELP_MARKDOWN",
    "MergeGateDecision",
    "ParsedWebhookEvent",
    "evaluate_pull_request",
    "handle_agent_command",
    "parse_webhook_event",
    "verify_github_signature",
]
