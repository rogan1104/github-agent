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
```

## Policy Configuration

Copy `agent-policy.example.yml` to `agent-policy.yml` and adjust to
your repository.

## Repository Layout

- `backend/` — FastAPI backend (policy, guardrails, graph, sandbox)
- `ide-extension/` — TypeScript VS Code extension
- `examples/sample_v1_v2_repo/` — placeholder for migration testing