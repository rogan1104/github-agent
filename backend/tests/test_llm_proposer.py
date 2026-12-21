"""Unit tests for the provider-agnostic LLM proposer using httpx.MockTransport."""

from __future__ import annotations

import json

import httpx
import pytest

from app.config import MigrationRule
from app.graph import (
    LLMConfig,
    build_migration_prompt,
    make_llm_proposer,
    parse_llm_json_response,
)


def _sample_rules():
    return [
        MigrationRule(
            name="v1_to_v2",
            source_pattern="billing.py",
            target_pattern="billing.py",
            file_globs=["*.py"],
            description="Upgrade tax math to Decimal",
        )
    ]


def test_gemini_proposer_formats_request_and_parses_fenced_json():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": '```json\n{"billing.py": "def tax(x): return x * 0.1"}\n```'
                                }
                            ]
                        }
                    }
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    cfg = LLMConfig(provider="gemini", model="gemini-2.0-flash", api_key="gem-key")
    proposer = make_llm_proposer(cfg, client=client, enforce_known_paths=True)

    result = proposer({"billing.py": "def tax(x): return 0"}, _sample_rules(), 0, None)
    assert "generativelanguage.googleapis.com" in captured["url"]
    assert "key=gem-key" in captured["url"]
    assert "billing.py" in captured["body"]["contents"][0]["parts"][0]["text"]
    assert result == {"billing.py": "def tax(x): return x * 0.1"}


def test_openai_proposer_formats_request_and_includes_traceback_on_retry():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["auth"] = request.headers.get("Authorization")
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": '{"billing.py": "def tax(x): return round(x * 0.1, 2)"}'
                        }
                    }
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    cfg = LLMConfig(provider="openai", model="gpt-4o-mini", api_key="oa-key")
    proposer = make_llm_proposer(cfg, client=client)

    result = proposer(
        {"billing.py": "def tax(x): return 0"},
        _sample_rules(),
        1,
        "AssertionError: assert 0 == 8.0",
    )
    assert captured["auth"] == "Bearer oa-key"
    prompt_text = captured["body"]["messages"][0]["content"]
    assert "AssertionError: assert 0 == 8.0" in prompt_text
    assert result == {"billing.py": "def tax(x): return round(x * 0.1, 2)"}


def test_anthropic_proposer_formats_request_and_parses_response():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["api_key"] = request.headers.get("x-api-key")
        captured["version"] = request.headers.get("anthropic-version")
        return httpx.Response(
            200,
            json={
                "content": [
                    {"type": "text", "text": '{"billing.py": "def tax(x): return x"}'}
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    cfg = LLMConfig(provider="anthropic", model="claude-3-5-sonnet-latest", api_key="ant-key")
    proposer = make_llm_proposer(cfg, client=client)

    result = proposer({"billing.py": "pass"}, _sample_rules(), 0, None)
    assert captured["api_key"] == "ant-key"
    assert captured["version"] == "2023-06-01"
    assert result == {"billing.py": "def tax(x): return x"}


def test_parse_llm_json_response_rejects_traversal_and_malformed():
    with pytest.raises(ValueError, match="traversal"):
        parse_llm_json_response('{"../secret.py": "hacked"}')

    with pytest.raises(ValueError, match="Absolute"):
        parse_llm_json_response('{"/etc/passwd": "hacked"}')

    with pytest.raises(ValueError, match="valid JSON"):
        parse_llm_json_response("Sure! Here is your code: not json")

    with pytest.raises(ValueError, match="unexpected file path"):
        parse_llm_json_response('{"other.py": "x = 1"}', allowed_keys=["billing.py"])


def test_build_migration_prompt_contains_traceback_when_provided():
    prompt = build_migration_prompt(
        {"a.py": "x = 1"},
        _sample_rules(),
        2,
        last_traceback="ValueError: boom",
    )
    assert "Attempt: 2" in prompt
    assert "ValueError: boom" in prompt
