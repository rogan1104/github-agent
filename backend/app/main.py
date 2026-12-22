"""FastAPI application entrypoint for GitHub Agent backend.

Provides health checks, deterministic PR guardrail evaluation, and GitHub App
webhook ingestion (with optional live GitHub API check-run & receipt posting).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse

from .audit_log import AuditSummary, DEFAULT_AUDIT_LOG_PATH, summarize_audit_history
from .config import AgentPolicy, load_policy
from .dashboard import render_dashboard_html
from .github_app.client import GitHubClient
from .github_app.commands import handle_agent_command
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
    return {"service": "GitHub Agent", "phase": "3 - Autonomous Execution"}


@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard() -> HTMLResponse:
    """Serve the interactive Guardrail Dashboard HTML page."""
    policy_path_env = os.environ.get("AGENT_POLICY_PATH", "").strip()
    policy_path = Path(policy_path_env) if policy_path_env else DEFAULT_POLICY_PATH
    policy = load_policy(policy_path)
    return HTMLResponse(content=render_dashboard_html(policy))


@app.get("/audit/summary", response_model=AuditSummary)
async def audit_summary(limit: int = 20) -> AuditSummary:
    """Return aggregated metrics from the append-only JSONL audit log."""
    log_env = os.environ.get("AGENT_AUDIT_LOG", "").strip()
    log_path = Path(log_env) if log_env else DEFAULT_AUDIT_LOG_PATH
    return summarize_audit_history(log_path=log_path, limit=limit)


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
    """Verify (when secret configured), parse, and optionally enforce GitHub webhooks."""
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

    github_token = os.environ.get("GITHUB_TOKEN", "").strip()
    if parsed.event_type == "issue_comment" and parsed.command:
        policy_path_env = os.environ.get("AGENT_POLICY_PATH", "").strip()
        policy_path = Path(policy_path_env) if policy_path_env else DEFAULT_POLICY_PATH
        policy = load_policy(policy_path)
        if github_token and parsed.repo_full_name and parsed.pr_number is not None:
            with GitHubClient(token=github_token) as gh:
                cmd_result = handle_agent_command(parsed, policy, github_client=gh)
            return {
                "status": "executed",
                "mode": "live",
                "event": parsed.model_dump(),
                "result": cmd_result,
            }
        cmd_result = handle_agent_command(parsed, policy, github_client=None)
        return {
            "status": "accepted",
            "mode": "dry_run",
            "event": parsed.model_dump(),
            "result": cmd_result,
        }

    if (
        parsed.event_type == "pull_request"
        and github_token
        and parsed.repo_full_name
        and parsed.pr_number is not None
    ):
        policy_path_env = os.environ.get("AGENT_POLICY_PATH", "").strip()
        policy_path = Path(policy_path_env) if policy_path_env else DEFAULT_POLICY_PATH
        policy = load_policy(policy_path)
        has_override = policy.guardrails.allow_no_fly_override_label in parsed.labels

        with GitHubClient(token=github_token) as gh:
            changed_files = gh.get_pr_files(parsed.repo_full_name, parsed.pr_number)
            decision = evaluate_pull_request(
                EvaluationRequest(
                    changed_files=changed_files,
                    has_no_fly_override=has_override,
                ),
                policy,
            )
            gh.post_pr_comment(
                parsed.repo_full_name,
                parsed.pr_number,
                decision.markdown_summary,
            )
            if parsed.head_sha:
                gh.create_check_run(
                    repo=parsed.repo_full_name,
                    name="GitHub Agent Guardrails",
                    head_sha=parsed.head_sha,
                    conclusion=decision.conclusion,
                    title=f"Guardrails: {decision.receipt.overall_status}",
                    summary=decision.markdown_summary,
                )

        return {
            "status": "evaluated",
            "mode": "live",
            "event": parsed.model_dump(),
            "conclusion": decision.conclusion,
            "receipt": decision.receipt.model_dump(),
        }

    return {
        "status": "accepted",
        "mode": "dry_run",
        "event": parsed.model_dump(),
    }
