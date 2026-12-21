"""Unit tests for GitHubClient using httpx.MockTransport."""

from __future__ import annotations

import base64
import json

import httpx

from app.github_app import GitHubClient


def test_github_client_all_operations():
    recorded = []

    def handler(request: httpx.Request) -> httpx.Response:
        recorded.append((request.method, str(request.url), request.content.decode("utf-8")))
        url = str(request.url)

        if request.method == "GET" and url.endswith("/pulls/42/files"):
            return httpx.Response(
                200,
                json=[{"filename": "billing.py"}, {"filename": "test_billing.py"}],
            )
        if request.method == "GET" and "/contents/billing.py" in url:
            encoded = base64.b64encode(b"def tax(x): return x\n").decode("ascii")
            return httpx.Response(
                200,
                json={"encoding": "base64", "content": encoded},
            )
        if request.method == "POST" and url.endswith("/issues/42/comments"):
            return httpx.Response(201, json={"id": 99, "body": "ok"})
        if request.method == "POST" and url.endswith("/check-runs"):
            return httpx.Response(201, json={"id": 100, "status": "completed"})
        if request.method == "POST" and url.endswith("/pulls"):
            return httpx.Response(201, json={"number": 43, "draft": True})

        return httpx.Response(404, json={"message": "not found"})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    gh = GitHubClient(token="ghp_test_token", client=http)

    files = gh.get_pr_files("acme/repo", 42)
    assert files == ["billing.py", "test_billing.py"]

    content = gh.get_file_content("acme/repo", "billing.py", ref="main")
    assert content == "def tax(x): return x\n"

    comment = gh.post_pr_comment("acme/repo", 42, "## Receipt PASS")
    assert comment["id"] == 99

    check = gh.create_check_run(
        repo="acme/repo",
        name="GitHub Agent Guardrails",
        head_sha="abc123",
        conclusion="success",
        title="Guardrails: PASS",
        summary="All checks passed.",
    )
    assert check["id"] == 100
    check_payload = json.loads(recorded[-1][2])
    assert check_payload["conclusion"] == "success"
    assert check_payload["status"] == "completed"

    pr = gh.create_draft_pr(
        repo="acme/repo",
        title="chore: migrate billing to V2",
        head="agent/billing-v2",
        base="main",
        body="Automated migration",
    )
    assert pr["draft"] is True
    pr_payload = json.loads(recorded[-1][2])
    assert pr_payload["draft"] is True
