# GitHub Agent — Architecture

**Core principle:** AI models can propose edits freely, but deterministic guardrails control what is allowed to change, what runs, what gets committed, and what can merge into `main`.

## End-to-End Flow

```mermaid
flowchart LR
    IDE["IDE (VS Code / Cursor)\nScope Lock & ApprovalReceipt"] --> HOOK["Git Pre-Commit Hook\n(app.cli check)"]
    HOOK --> WH["GitHub Webhook\n(POST /webhooks/github)"]
    WH --> GATE["Merge Gate\n(evaluate_pull_request)"]
    GATE --> P["Policy Engine\n(No-Fly Zones & Scope)"]
    GATE --> A["AST Checker\n(Symbol Lock & Caller Map)"]
    GATE --> I["Intent Checker\n(Intent-to-Diff Drift)"]
    GATE --> S["Secret Scanner\n(Masked Leak Detection)"]
    GATE --> R["ApprovalReceipt Verifier\n(Canonical HMAC-SHA256)"]
    GATE --> MG["LangGraph / FSM Migration\n(Dry-Run + Self-Healing Retries)"]
    MG --> SB["Docker / Tempdir Sandbox\n(Pytest + Differential Test)"]
    SB --> REC["PR Verification Receipt\n(Markdown + Check Run)"]
    REC --> LOG["Append-Only Audit Log\n(.github-agent/audit.jsonl)"]
```

## Module Responsibility Map

### Backend (`backend/app/`)
- [config.py](backend/app/config.py) — Pydantic v2 policy schema (`AgentPolicy`, `ScopeRule`, `MigrationRule`, `GuardrailsConfig`) and `load_policy()`.
- [main.py](backend/app/main.py) — FastAPI service (`/health`, `/dashboard`, `/audit/summary`, `/guardrails/evaluate`, `/webhooks/github`).
- [cli.py](backend/app/cli.py) — Unified stdlib CLI (`check`, `dry-run`, `receipt`, `demo`, `install-hook`, `uninstall-hook`, `audit`).
- [dashboard.py](backend/app/dashboard.py) — Self-contained HTML Guardrail Dashboard with live `/guardrails/evaluate` tester.
- [hooks.py](backend/app/hooks.py) — Managed git pre-commit hook installer (`# managed-by: github-agent`).
- [audit\_log.py](backend/app/audit_log.py) — Append-only JSONL audit log and summary metrics.
- [guardrails/policy\_engine.py](backend/app/guardrails/policy_engine.py) — Deterministic No-Fly Zone and file-scope evaluation.
- [guardrails/ast\_checker.py](backend/app/guardrails/ast_checker.py) — Tree-sitter / stdlib `ast` diff checker, symbol scoping, and caller impact map.
- [guardrails/intent\_checker.py](backend/app/guardrails/intent_checker.py) — Intent-to-Diff drift detector with optional `judge_fn`.
- [guardrails/secret\_scanner.py](backend/app/guardrails/secret_scanner.py) — Masked regex scanner for newly added hardcoded credentials.
- [guardrails/receipt.py](backend/app/guardrails/receipt.py) — `PRVerificationReceipt` model and Markdown PR Audit Card renderer.
- [guardrails/receipt\_verifier.py](backend/app/guardrails/receipt_verifier.py) — Canonical sorted-key JSON HMAC-SHA256 `ApprovalReceipt` signing and verification.
- [github\_app/webhooks.py](backend/app/github_app/webhooks.py) — Constant-time HMAC webhook signature verifier and event parser.
- [github\_app/client.py](backend/app/github_app/client.py) — `httpx`-based GitHub REST API client (`get_pr_files`, `get_file_content`, `post_pr_comment`, `create_check_run`, `create_draft_pr`).
- [github\_app/merge\_gate.py](backend/app/github_app/merge_gate.py) — Orchestrates all deterministic guardrails into a `MergeGateDecision`.
- [graph/dry\_run.py](backend/app/graph/dry_run.py) — Read-only migration risk tiering (`SAFE_AUTO_MIGRATE`, `NEEDS_HUMAN_REVIEW`, `DYNAMIC_RISKY`).
- [graph/test\_backfill.py](backend/app/graph/test_backfill.py) — Untested symbol discovery and Pytest stub generation.
- [graph/llm\_proposer.py](backend/app/graph/llm_proposer.py) — Provider-agnostic HTTP proposer (Gemini, OpenAI, Anthropic).
- [graph/migration\_graph.py](backend/app/graph/migration_graph.py) — LangGraph / deterministic FSM migration workflow with bounded retry loop.
- [sandbox/docker\_runner.py](backend/app/sandbox/docker_runner.py) — Isolated Docker / subprocess-tempdir Pytest runner.
- [sandbox/differential\_tester.py](backend/app/sandbox/differential_tester.py) — Isolated V1-vs-V2 differential equivalence tester.

### IDE Extension (`ide-extension/src/`)
- [scopeLock.ts](ide-extension/src/scopeLock.ts) — POSIX glob matcher and file scope classifier.
- [watcher.ts](ide-extension/src/watcher.ts) — Debounced out-of-scope and No-Fly Zone change watcher.
- [quarantineBranchManager.ts](ide-extension/src/quarantineBranchManager.ts) — Non-destructive `quarantine/<slug>` branch plan builder and executor.
- [approvalReceipts.ts](ide-extension/src/approvalReceipts.ts) — Cross-language canonical JSON HMAC-SHA256 `ApprovalReceipt` signer.
- [extension.ts](ide-extension/src/extension.ts) — Thin VS Code / Cursor API wrapper registering the 4 guardrail commands.
