# GitHub Agent

Autonomous PR, Codebase Migration & Scope-Guardrail Agent.

AI models can propose code edits freely, but deterministic guardrails
control what is allowed to change, what runs, what gets committed, and
what can merge into `main`.

## Tech Stack

- **Orchestration & Backend**: Python 3.11+, FastAPI, LangGraph
- **Code Intelligence**: Tree-sitter (AST parsing, symbol scoping,
  blast-radius/caller tracing, dry-run risk tiering)
- **Verification Sandbox**: Docker + Pytest (isolated test execution &
  V1-vs-V2 differential testing)
- **Repo Governance**: GitHub App (API + Webhooks + Branch Protection
  Checks + PR Verification Receipts)
- **IDE Extension**: TypeScript + VS Code Extension API (compatible
  with VS Code and Cursor)

## Architecture Summary

The project is a monorepo with a `backend/` (Python) and an
`ide-extension/` (TypeScript/VS Code). Deterministic guardrails sit
between AI proposals and repo changes; no change reaches a branch
without passing policy checks and verification.

## Phase Build Plan

### Phase 1 — Core Guardrails MVP

- Repo policy config (`agent-policy.yml` with No-Fly Zones and scope
  rules), Tree-sitter AST diff checker, GitHub App webhook server,
  and PR Verification Receipt generator.

### Phase 2 — IDE Integration

- VS Code/Cursor extension with Scope Lock, real-time
  out-of-scope edit detection, Quarantine branches
  (`quarantine/<task>`), Intent-to-Diff note capture, and signed
  Approval Receipts attached to commits.

### Phase 3 — Autonomous Execution

- LangGraph state machine for V1-to-V2 codebase migrations (with
  read-only dry-run risk tiering), automated Pytest unit test
  backfilling, Docker sandbox runner with bounded self-healing retry
  loop (max 3 attempts), and V1-vs-V2 differential testing.

## Getting Started

```bash
cd backend
pip install -e .  # or install dependencies listed in backend/pyproject.toml
python -c "from app.main import app; print('ok')"  # health app import check
```

## Quick Start / Running Tests & Demo

```bash
# Run backend test suite
cd backend
pytest -v

# Run end-to-end Phase 3 V1 -> V2 migration demo
cd ..
python3 examples/sample_v1_v2_repo/run_demo.py

# Validate policy & run deterministic guardrail benchmark scorecard
cd backend
python3 -m app.cli validate-policy --policy ../agent-policy.example.yml
python3 -m app.cli benchmark
```

## Environment Variables

| Variable | Purpose |
| --- | --- |
| `GITHUB_WEBHOOK_SECRET` | HMAC-SHA256 secret used to verify `X-Hub-Signature-256` on `POST /webhooks/github` |
| `GITHUB_TOKEN` | GitHub token enabling live PR file fetching, receipt comments, and Check Runs on webhooks |
| `AGENT_POLICY_PATH` | Optional path to a custom `agent-policy.yml` (defaults to `agent-policy.example.yml`) |
| `LLM_PROVIDER` | Provider for `make_llm_proposer()`: `gemini` (default), `openai`, or `anthropic` |
| `LLM_MODEL` | Optional model override (defaults to `gemini-2.0-flash`, `gpt-4o-mini`, or `claude-3-5-sonnet-latest`) |
| `LLM_API_KEY` | API key for the selected LLM provider (falls back to `GEMINI_API_KEY`, `OPENAI_API_KEY`, or `ANTHROPIC_API_KEY`) |

## Policy Configuration

Copy `agent-policy.example.yml` to `agent-policy.yml` and adjust to
your repository.

## Repository Layout

- `backend/` — FastAPI backend (policy, guardrails, graph, sandbox)
- `ide-extension/` — TypeScript VS Code extension
- `examples/sample_v1_v2_repo/` — placeholder for migration testing