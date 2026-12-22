"""GitHub REST API client powered by ``httpx``."""

from __future__ import annotations

import base64
from typing import Any, Dict, List, Literal, Optional

import httpx

CheckConclusion = Literal["success", "failure"]


class GitHubClient:
    """Minimal GitHub REST API v3 client with injectable ``httpx.Client``."""

    def __init__(
        self,
        token: str,
        base_url: str = "https://api.github.com",
        client: Optional[httpx.Client] = None,
        timeout_seconds: float = 30.0,
    ) -> None:
        self.token = token
        self.base_url = base_url.rstrip("/")
        self._owns_client = client is None
        self._client = (
            client
            if client is not None
            else httpx.Client(timeout=timeout_seconds)
        )

    def _headers(self) -> Dict[str, str]:
        return {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self.token}",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> "GitHubClient":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def get_pull_request(self, repo: str, pr_number: int) -> Dict[str, Any]:
        """Return pull request metadata (including ``head.sha``)."""
        url = f"{self.base_url}/repos/{repo}/pulls/{pr_number}"
        resp = self._client.get(url, headers=self._headers())
        resp.raise_for_status()
        return resp.json()

    def get_pr_files(
        self,
        repo: str,
        pr_number: int,
        include_removed: bool = True,
    ) -> List[str]:
        """Return changed file paths for a pull request.

        Pass ``include_removed=False`` when fetching contents at the PR head,
        where files deleted by the PR no longer exist.
        """
        url = f"{self.base_url}/repos/{repo}/pulls/{pr_number}/files"
        resp = self._client.get(url, headers=self._headers())
        resp.raise_for_status()
        items = resp.json()
        return [
            item["filename"]
            for item in items
            if isinstance(item, dict)
            and "filename" in item
            and (include_removed or item.get("status") != "removed")
        ]

    def get_file_content(self, repo: str, path: str, ref: str) -> str:
        """Fetch and base64-decode a file's UTF-8 content at a given git ref."""
        clean_path = path.lstrip("/")
        url = f"{self.base_url}/repos/{repo}/contents/{clean_path}"
        resp = self._client.get(url, headers=self._headers(), params={"ref": ref})
        resp.raise_for_status()
        payload = resp.json()
        encoded = payload.get("content", "")
        if payload.get("encoding") == "base64":
            return base64.b64decode(encoded).decode("utf-8")
        return str(encoded)

    def post_pr_comment(self, repo: str, pr_number: int, body: str) -> Dict[str, Any]:
        """Post a PR comment (e.g. rendered PR Verification Receipt Markdown)."""
        url = f"{self.base_url}/repos/{repo}/issues/{pr_number}/comments"
        resp = self._client.post(url, headers=self._headers(), json={"body": body})
        resp.raise_for_status()
        return resp.json()

    def create_check_run(
        self,
        repo: str,
        name: str,
        head_sha: str,
        conclusion: CheckConclusion,
        title: str,
        summary: str,
    ) -> Dict[str, Any]:
        """Create a completed GitHub Check Run reporting guardrail status."""
        url = f"{self.base_url}/repos/{repo}/check-runs"
        body = {
            "name": name,
            "head_sha": head_sha,
            "status": "completed",
            "conclusion": conclusion,
            "output": {
                "title": title,
                "summary": summary,
            },
        }
        resp = self._client.post(url, headers=self._headers(), json=body)
        resp.raise_for_status()
        return resp.json()

    def create_draft_pr(
        self,
        repo: str,
        title: str,
        head: str,
        base: str,
        body: str,
        draft: bool = True,
    ) -> Dict[str, Any]:
        """Open a pull request (enforces ``draft=True`` by default)."""
        url = f"{self.base_url}/repos/{repo}/pulls"
        payload = {
            "title": title,
            "head": head,
            "base": base,
            "body": body,
            "draft": draft,
        }
        resp = self._client.post(url, headers=self._headers(), json=payload)
        resp.raise_for_status()
        return resp.json()
