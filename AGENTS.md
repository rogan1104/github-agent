# AGENTS.md — GitHub Agent

## Project Overview

**GitHub Agent** is an autonomous PR, codebase migration, and scope-guardrail agent.

**Core philosophy:** AI models can propose code edits freely, but deterministic guardrails control what is allowed to change, what runs, what gets committed, and what can merge into `main`.

## Repository Layout

- `backend/` — Python backend (FastAPI, policy engine, guardrails, LangGraph, sandbox, tests)
  - `backend/app/config.py` — Pydantic v2 policy schema (`AgentPolicy`, `ScopeRule`, `MigrationRule`, `GuardrailsConfig`) and `load_policy()`
  - `backend/app/guardrails/policy_engine.py` — Deterministic No-Fly Zone and active-scope evaluation (`evaluate_changed_files()`)
  - `backend/app/github_app/` — GitHub App webhook/check integration (scaffold)
  - `backend/app/main.py` — FastAPI entrypoint (`/health`, `/`)
  - `backend/graph/` — LangGraph migration state machine (scaffold)
  - `backend/sandbox/` — Docker + Pytest runner (scaffold)
  - `backend/tests/` — Unit tests (`test_policy_engine.py`)
- `ide-extension/` — TypeScript VS Code/Cursor extension (`scopeLock.ts`, `watcher.ts`, `quarantineBranchManager.ts`, `approvalReceipts.ts`)
- `examples/sample_v1_v2_repo/` — Sample target repo for migration testing
- `agent-policy.example.yml` — Reference policy configuration

## Tech Stack

- **Backend & Orchestration:** Python 3.11+, FastAPI, Pydantic v2, PyYAML, LangGraph
- **Code Intelligence:** Tree-sitter (AST parsing, symbol scoping, blast-radius/caller tracing, dry-run risk tiering)
- **Verification Sandbox:** Docker + Pytest (isolated execution & V1-vs-V2 differential testing)
- **Repo Governance:** GitHub App (API, Webhooks, Branch Protection Checks, PR Verification Receipts)
- **IDE Extension:** TypeScript + VS Code Extension API (VS Code and Cursor)

## Roadmap

### Phase 1 — Core Guardrails MVP
- [x] Policy config (`agent-policy.yml`), No-Fly Zones, and file scope checker
- [ ] Tree-sitter AST diff checker, symbol-level scope locking, and caller blast-radius map
- [ ] GitHub App webhook server, merge gate checks, and PR Verification Receipt

### Phase 2 — IDE Integration
- VS Code/Cursor extension with Scope Lock, real-time out-of-scope edit detection, Quarantine branches (`quarantine/<task>`), Intent-to-Diff note capture, and signed Approval Receipts attached to commits.

### Phase 3 — Autonomous Execution
- LangGraph migration state machine (V1-to-V2 dry-run risk tiering + edits), automated Pytest unit test backfilling, Docker sandbox runner with bounded self-healing retry loop (max 3 attempts), and V1-vs-V2 differential testing.

## Coding Conventions

- **Strict deterministic guardrails:** Never weaken or bypass No-Fly Zone, scope, or verification checks with LLM judgment. Keep policy evaluation deterministic, side-effect free, and thoroughly unit-tested.
- **Configuration errors fail fast:** Invalid policy YAML, schema validation failures, and unknown `active_scope_name` values must raise exceptions (`FileNotFoundError` / `ValueError`), never be converted into per-file `PolicyViolation` results.
- **Schemas & typing:** Use Pydantic v2 for config/API models and explicit type hints across Python and TypeScript modules. Keep changes minimal and scoped to the current task.
- **Always verify with pytest:** After any backend change, run:
  ```bash
  cd backend && pytest -v
  ```
