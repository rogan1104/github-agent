"""Provider-agnostic LLM proposer compatible with ``run_migration_workflow``.

Supports Gemini (``generateContent``), OpenAI (``/v1/chat/completions``), and
Anthropic (``/v1/messages``) via ``httpx`` with zero extra SDK dependencies.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List, Literal, Optional, Tuple

import httpx
from pydantic import BaseModel, Field

from ..config import MigrationRule
from ..guardrails.policy_engine import normalize_path
from .migration_graph import ProposerFn

LLMProvider = Literal["gemini", "openai", "anthropic"]

_DEFAULT_MODELS: Dict[LLMProvider, str] = {
    "gemini": "gemini-2.0-flash",
    "openai": "gpt-4o-mini",
    "anthropic": "claude-3-5-sonnet-latest",
}

_PROVIDER_KEY_ENV: Dict[LLMProvider, str] = {
    "gemini": "GEMINI_API_KEY",
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
}

_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*\n(.*?)\n```$", re.DOTALL | re.IGNORECASE)


class LLMConfig(BaseModel):
    """Configuration for an HTTP-backed LLM proposer."""

    provider: LLMProvider = "gemini"
    model: str = "gemini-2.0-flash"
    api_key: str
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    timeout_seconds: float = Field(default=60.0, gt=0.0)

    @classmethod
    def from_env(cls) -> "LLMConfig":
        """Build an ``LLMConfig`` from environment variables.

        Reads ``LLM_PROVIDER`` (default ``"gemini"``), ``LLM_MODEL``, and
        ``LLM_API_KEY`` (falling back to ``GEMINI_API_KEY``, ``OPENAI_API_KEY``,
        or ``ANTHROPIC_API_KEY``).
        """
        raw_provider = os.environ.get("LLM_PROVIDER", "gemini").strip().lower()
        if raw_provider not in ("gemini", "openai", "anthropic"):
            raise ValueError(
                f"Unsupported LLM_PROVIDER={raw_provider!r}. "
                "Expected one of: gemini, openai, anthropic."
            )
        provider: LLMProvider = raw_provider  # type: ignore[assignment]
        model = os.environ.get("LLM_MODEL", "").strip() or _DEFAULT_MODELS[provider]
        api_key = (
            os.environ.get("LLM_API_KEY", "").strip()
            or os.environ.get(_PROVIDER_KEY_ENV[provider], "").strip()
        )
        if not api_key:
            raise ValueError(
                f"Missing API key for provider '{provider}'. "
                f"Set LLM_API_KEY or {_PROVIDER_KEY_ENV[provider]}."
            )
        return cls(provider=provider, model=model, api_key=api_key)


def build_migration_prompt(
    files: Dict[str, str],
    rules: List[MigrationRule],
    attempt: int,
    last_traceback: Optional[str] = None,
) -> str:
    """Build a deterministic migration prompt asking for strict JSON file output."""
    rule_lines = [
        f"- {r.name}: source={r.source_pattern}, target={r.target_pattern}"
        + (f" ({r.description})" if r.description else "")
        for r in rules
    ]
    file_blocks = [
        f"### FILE: {path}\n```python\n{content}\n```"
        for path, content in sorted(files.items())
    ]

    parts: List[str] = [
        "You are an autonomous codebase migration assistant.",
        "Propose minimal, behavior-preserving edits that satisfy the migration rules below.",
        "Respond with ONLY a valid JSON object mapping relative file paths to the FULL updated file contents.",
        "Do not include explanations or markdown outside the JSON object.",
        "",
        f"Attempt: {attempt}",
        "",
        "## Migration Rules",
        "\n".join(rule_lines) if rule_lines else "- (none provided)",
        "",
        "## Repository Files",
        "\n\n".join(file_blocks),
    ]

    if last_traceback:
        parts.extend(
            [
                "",
                "## Previous Test / Verification Failure Traceback",
                "Fix the root cause of this failure in your updated proposal:",
                "```",
                last_traceback.strip(),
                "```",
            ]
        )

    return "\n".join(parts)


def _strip_code_fences(text: str) -> str:
    stripped = text.strip()
    match = _CODE_FENCE_RE.match(stripped)
    if match:
        return match.group(1).strip()
    return stripped


def _validate_relative_path(raw_path: str) -> str:
    if "\x00" in raw_path:
        raise ValueError(f"Unsafe path containing null byte: {raw_path!r}")
    norm = normalize_path(raw_path)
    if not norm or norm.startswith("/"):
        raise ValueError(f"Absolute or empty path rejected from LLM output: {raw_path!r}")
    parts = norm.split("/")
    if ".." in parts:
        raise ValueError(f"Path traversal rejected from LLM output: {raw_path!r}")
    return norm


def parse_llm_json_response(
    raw_text: str,
    allowed_keys: Optional[List[str]] = None,
) -> Dict[str, str]:
    """Parse strict JSON mapping relative file paths to updated file contents.

    Strips optional ```json markdown fences, rejects malformed JSON, rejects
    path traversal, and rejects unexpected keys if *allowed_keys* is provided.
    """
    cleaned = _strip_code_fences(raw_text)
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise ValueError(f"LLM response is not valid JSON: {exc}") from exc

    if not isinstance(parsed, dict):
        raise ValueError(
            f"Expected LLM response to be a JSON object, got {type(parsed).__name__}."
        )

    allowed_norm = (
        {normalize_path(k) for k in allowed_keys} if allowed_keys is not None else None
    )
    result: Dict[str, str] = {}
    for key, value in parsed.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise ValueError("LLM JSON response must map string paths to string contents.")
        norm_key = _validate_relative_path(key)
        if allowed_norm is not None and norm_key not in allowed_norm:
            raise ValueError(
                f"LLM response contained unexpected file path '{norm_key}'. "
                f"Allowed paths: {sorted(allowed_norm)}"
            )
        result[norm_key] = value
    return result


def build_provider_request(
    config: LLMConfig,
    prompt: str,
) -> Tuple[str, Dict[str, str], Dict[str, Any]]:
    """Build ``(url, headers, json_body)`` for the configured LLM provider."""
    if config.provider == "gemini":
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{config.model}:generateContent?key={config.api_key}"
        )
        headers = {"Content-Type": "application/json"}
        body: Dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": config.temperature},
        }
        return url, headers, body

    if config.provider == "openai":
        url = "https://api.openai.com/v1/chat/completions"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {config.api_key}",
        }
        body = {
            "model": config.model,
            "temperature": config.temperature,
            "messages": [{"role": "user", "content": prompt}],
        }
        return url, headers, body

    if config.provider == "anthropic":
        url = "https://api.anthropic.com/v1/messages"
        headers = {
            "Content-Type": "application/json",
            "x-api-key": config.api_key,
            "anthropic-version": "2023-06-01",
        }
        body = {
            "model": config.model,
            "max_tokens": 4096,
            "temperature": config.temperature,
            "messages": [{"role": "user", "content": prompt}],
        }
        return url, headers, body

    raise ValueError(f"Unsupported LLM provider: {config.provider}")


def extract_provider_text(provider: LLMProvider, response_json: Dict[str, Any]) -> str:
    """Extract the generated text string from a provider JSON response."""
    try:
        if provider == "gemini":
            return str(response_json["candidates"][0]["content"]["parts"][0]["text"])
        if provider == "openai":
            return str(response_json["choices"][0]["message"]["content"])
        if provider == "anthropic":
            return str(response_json["content"][0]["text"])
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError(
            f"Unexpected response structure from provider '{provider}': {exc}"
        ) from exc
    raise ValueError(f"Unsupported LLM provider: {provider}")


def make_llm_proposer(
    config: LLMConfig,
    client: Optional[httpx.Client] = None,
    enforce_known_paths: bool = False,
) -> ProposerFn:
    """Return a callable compatible with ``run_migration_workflow(proposer_fn=...)``."""

    def _propose(
        files: Dict[str, str],
        rules: List[MigrationRule],
        attempt: int,
        last_traceback: Optional[str],
    ) -> Dict[str, str]:
        prompt = build_migration_prompt(files, rules, attempt, last_traceback)
        url, headers, body = build_provider_request(config, prompt)

        owns_client = client is None
        http = client if client is not None else httpx.Client(timeout=config.timeout_seconds)
        try:
            response = http.post(url, headers=headers, json=body)
            response.raise_for_status()
            data = response.json()
        finally:
            if owns_client:
                http.close()

        text = extract_provider_text(config.provider, data)
        allowed = list(files.keys()) if enforce_known_paths else None
        return parse_llm_json_response(text, allowed_keys=allowed)

    return _propose
