# AGENTS.md — GitHub Agent

## Project Overview

**GitHub Agent** is an autonomous PR, codebase migration, and scope-guardrail agent.

**Core philosophy:** AI models can propose code edits freely, but deterministic guardrails control what is allowed to change, what runs, what gets committed, and what can merge into `main`.

## Repository Layout

- `backend/` — Python backend (FastAPI, policy engine, guardrails, LangGraph, sandbox, tests)
  - `backend/app/config.py` — Pydantic v2 policy schema (`AgentPolicy`, `ScopeRule`, `MigrationRule`, `GuardrailsConfig`) and `load_policy()`
  - `backend/app/guardrails/policy_engine.py` — Deterministic No-Fly Zone and active-scope evaluation (`evaluate_changed_files()`)
  - `backend/app/guardrails/ast_checker.py` — Tree-sitter / stdlib `ast` diff checker, symbol scoping, and caller impact map
  - `backend/app/guardrails/receipt.py` — `PRVerificationReceipt` model and Markdown audit card renderer
  - `backend/app/guardrails/receipt_verifier.py` — Canonical HMAC-SHA256 `ApprovalReceipt` signing and verification
  - `backend/app/github_app/` — GitHub App webhook handler (`webhooks.py`) and PR merge gate (`merge_gate.py`)
  - `backend/app/graph/` — Dry-run risk tiering (`dry_run.py`), test backfill (`test_backfill.py`), and LangGraph/FSM migration workflow (`migration_graph.py`)
  - `backend/app/sandbox/` — Isolated Docker/subprocess Pytest runner (`docker_runner.py`) and V1-vs-V2 differential tester (`differential_tester.py`)
  - `backend/app/main.py` — FastAPI entrypoint (`/health`, `/`, `/guardrails/evaluate`, `/webhooks/github`)
  - `backend/tests/` — Unit tests (`test_policy_engine.py`, `test_ast_checker.py`, `test_receipt_and_gate.py`, `test_receipt_verifier.py`, `test_sandbox_and_diff.py`, `test_migration_graph.py`)
- `ide-extension/` — TypeScript VS Code/Cursor extension (`scopeLock.ts`, `watcher.ts`, `quarantineBranchManager.ts`, `approvalReceipts.ts`, `extension.ts`)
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
- [x] Tree-sitter AST diff checker (with stdlib `ast` fallback), symbol-level scope locking, and caller blast-radius map
- [x] GitHub App webhook server, merge gate checks, and PR Verification Receipt

### Phase 2 — IDE Integration
- [x] Framework-agnostic core modules (`scopeLock.ts`, `watcher.ts`, `quarantineBranchManager.ts`, `approvalReceipts.ts`) and VS Code/Cursor entrypoint (`extension.ts`)
- [x] Backend signed `ApprovalReceipt` verifier (`receipt_verifier.py`) integrated with merge gate using canonical JSON HMAC-SHA256 signatures
- [ ] Live VS Code/Cursor packaging & `tsc` compilation verification (requires `typescript` + `@types/vscode` install)

### Phase 3 — Autonomous Execution
- [x] Dry-run migration risk tiering (`SAFE_AUTO_MIGRATE` / `NEEDS_HUMAN_REVIEW` / `DYNAMIC_RISKY`) and Pytest backfill stub discovery
- [x] Docker + subprocess-tempdir Pytest sandbox runner and isolated V1-vs-V2 differential equivalence tester
- [x] LangGraph / deterministic FSM migration state machine with bounded self-healing retry loop (max 3 attempts) and runnable V1→V2 demo (`examples/sample_v1_v2_repo/run_demo.py`)

## Coding Conventions

- **Strict deterministic guardrails:** Never weaken or bypass No-Fly Zone, scope, or verification checks with LLM judgment. Keep policy evaluation deterministic, side-effect free, and thoroughly unit-tested.
- **Configuration errors fail fast:** Invalid policy YAML, schema validation failures, and unknown `active_scope_name` values must raise exceptions (`FileNotFoundError` / `ValueError`), never be converted into per-file `PolicyViolation` results.
- **Schemas & typing:** Use Pydantic v2 for config/API models and explicit type hints across Python and TypeScript modules. Keep changes minimal and scoped to the current task.
- **Always verify with pytest:** After any backend change, run:
  ```bash
  cd backend && pytest -v
  ```
