"""GitHub App integration package (webhooks and PR merge gate)."""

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
    "EvaluationRequest",
    "FileDiff",
    "MergeGateDecision",
    "ParsedWebhookEvent",
    "evaluate_pull_request",
    "parse_webhook_event",
    "verify_github_signature",
]
