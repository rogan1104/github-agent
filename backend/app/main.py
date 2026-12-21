"""FastAPI application entrypoint for GitHub Agent backend.

Provides health checks, deterministic PR guardrail evaluation, and GitHub App
webhook ingestion endpoints.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import FastAPI, Header, HTTPException, Request

from .config import AgentPolicy, load_policy
from .github_app.merge_gate import (
    EvaluationRequest,
    MergeGateDecision,
    evaluate_pull_request,
)
from .github_app.webhooks import parse_webhook_event, verify_github_signature

DEFAULT_POLICY_PATH = Path(__file__).resolve().parents[2] / "agent-policy.example.yml"

app = FastAPI(title="GitHub Agent", version="0.1.0")


class GuardrailsEvaluatePayload(EvaluationRequest):
    """HTTP request payload extending ``EvaluationRequest`` with optional policy."""

    policy_path: Optional[str] = None
    policy: Optional[AgentPolicy] = None


@app.get("/health")
async def health() -> Dict[str, str]:
    """Health-check endpoint to verify the backend is running."""
    return {"status": "ok"}


@app.get("/")
async def root() -> Dict[str, str]:
    """Root endpoint returning basic service info."""
    return {"service": "GitHub Agent", "phase": "1 - Core Guardrails MVP"}


@app.post("/guardrails/evaluate", response_model=MergeGateDecision)
async def guardrails_evaluate(payload: GuardrailsEvaluatePayload) -> MergeGateDecision:
    """Evaluate changed files and optional Python diffs against a policy."""
    try:
        if payload.policy is not None:
            policy = payload.policy
        else:
            policy_path = Path(payload.policy_path) if payload.policy_path else DEFAULT_POLICY_PATH
            policy = load_policy(policy_path)
        return evaluate_pull_request(payload, policy)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/webhooks/github")
async def github_webhook(
    request: Request,
    x_github_event: Optional[str] = Header(default=None),
    x_hub_signature_256: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    """Verify (when secret configured), parse, and acknowledge GitHub webhooks."""
    raw_body = await request.body()
    webhook_secret = os.environ.get("GITHUB_WEBHOOK_SECRET", "")

    if webhook_secret:
        if not verify_github_signature(raw_body, x_hub_signature_256, webhook_secret):
            raise HTTPException(status_code=401, detail="Invalid webhook signature")

    if not x_github_event:
        raise HTTPException(status_code=400, detail="Missing X-GitHub-Event header")

    try:
        body_json = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail=f"Invalid JSON payload: {exc}") from exc

    parsed = parse_webhook_event(x_github_event, body_json)
    if parsed is None:
        return {"status": "ignored", "event_type": x_github_event}

    return {"status": "accepted", "event": parsed.model_dump()}
