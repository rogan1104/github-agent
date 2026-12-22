# Changelog

All notable changes to **GitHub Agent** are documented in this file.

## [v1.0.0] — 2026-12-22

First stable release implementing deterministic scope guardrails, IDE integration, autonomous V1→V2 migration orchestration, and CI/developer tooling.

### Added
- **Core Guardrails MVP (`6425c6a`):** Pydantic v2 `agent-policy.yml` schema (`load_policy`), No-Fly Zones, active-scope evaluation (`policy_engine.py`), Tree-sitter / stdlib `ast` diff checker with symbol locking and caller blast-radius map (`ast_checker.py`), `PRVerificationReceipt` Markdown audit card (`receipt.py`), GitHub App HMAC-SHA256 webhook handler (`webhooks.py`), and PR merge gate (`merge_gate.py`).
- **IDE Integration & Signed Approval Receipts (`df92bf7`):** Canonical sorted-key JSON HMAC-SHA256 `ApprovalReceipt` verifier (`receipt_verifier.py`) integrated with the merge gate; framework-agnostic VS Code / Cursor extension core modules (`scopeLock.ts`, `watcher.ts`, `quarantineBranchManager.ts`, `approvalReceipts.ts`) and `extension.ts` command wrapper.
- **Autonomous Execution Engine & Demo (`c294680`):** Isolated Docker / subprocess-tempdir Pytest sandbox (`docker_runner.py`), V1-vs-V2 differential equivalence tester (`differential_tester.py`), dry-run risk tiering (`dry_run.py`), untested symbol discovery & Pytest stub backfill (`test_backfill.py`), LangGraph / deterministic FSM migration workflow with bounded retry loop (`migration_graph.py`), and runnable V1→V2 demo (`examples/sample_v1_v2_repo/run_demo.py`).
- **Production Integration & CI (`c608591`):** Provider-agnostic HTTP LLM proposer supporting Gemini, OpenAI, and Anthropic (`llm_proposer.py`), `httpx`-based `GitHubClient` (`client.py`), live webhook enforcement in `main.py`, and GitHub Actions CI workflow (`.github/workflows/github-agent-ci.yml`).
- **Intent Drift, CLI & Dashboard (`0e6004c`):** Deterministic + pluggable Intent-to-Diff drift checker (`intent_checker.py`), unified stdlib `argparse` CLI (`cli.py`), and self-contained HTML Guardrail Dashboard at `GET /dashboard` (`dashboard.py`).
- **Pre-Commit Hook, Audit Log & E2E Test (`caa001a`):** Managed git pre-commit hook installer (`hooks.py`), append-only JSONL audit log & summary metrics (`audit_log.py`), `GET /audit/summary` endpoint, and end-to-end rogue-vs-clean pipeline test (`test_e2e_pipeline.py`).
- **Secret Scanner, Docker Compose & Architecture Docs (`52fc566`):** Masked regex secret-leak scanner on added diff lines (`secret_scanner.py`), non-root Python 3.11-slim `Dockerfile`, `docker-compose.yml`, `.env.example`, and `ARCHITECTURE.md`.
- **JS/TSX Symbol Scoping, `@agent` Commands & IDE Tests (`f8ec02a`):** JS/TS/TSX symbol diffing (`js_ast_checker.py`), deterministic `@agent` PR comment command execution (`commands.py`), and Node built-in `node:test` suite (`ide-extension/tests/core.test.mjs`).
- **Policy Validator, Benchmark Scorecard & Contributor Guide (`c79801d`):** Semantic policy validator (`policy_validator.py`), 11-scenario deterministic guardrail benchmark harness (`benchmark.py`, `11/11` passed, `100.0%` catch rate, `0.0%` false positives), and `CONTRIBUTING.md`.
