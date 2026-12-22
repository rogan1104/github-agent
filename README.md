# GitHub Agent

![Version](https://img.shields.io/badge/version-v1.0.0-blue)
![Python](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)
![Node](https://img.shields.io/badge/node-22%2B-339933?logo=node.js&logoColor=white)
![Tests](https://img.shields.io/badge/tests-94%20Python%20%7C%206%20Node%20passing-brightgreen)
![Benchmark](https://img.shields.io/badge/benchmark-100%25%20catch%20%7C%200%25%20FP-success)

**Autonomous PR, Codebase Migration & Scope-Guardrail Agent.**

AI models can propose code edits freely, but **deterministic guardrails** control what is allowed to change, what runs, what gets committed, and what can merge into `main`.

## Demo & Visual Preview

<!-- Add screenshots or GIFs to docs/assets/ and uncomment below:
![End-to-End Demo](docs/assets/demo.gif)
![Live Guardrail Dashboard](docs/assets/dashboard.png)
![PR Verification Receipt](docs/assets/pr-receipt.png)
-->

_Visual assets placeholder directory: [`docs/assets/`](docs/assets/)._

## Guardrail Benchmark Scorecard

Verified deterministically across 11 built-in scenarios (9 rogue + 2 clean):

- **Cases Passed:** `11/11`
- **Rogue Catch Rate:** `100.0%`
- **False Positive Rate:** `0.0%`
- **Total Runtime:** `1.42 ms`

| Case | Category | Expected | Actual | Result | Violations |
| --- | --- | --- | --- | --- | --- |
| `no_fly_zone_auth_edit` | `no_fly_zone` | `BLOCKED` | `BLOCKED` | **PASS** | `no_fly_zone`, `out_of_scope` |
| `out_of_scope_header_tsx` | `file_scope` | `BLOCKED` | `BLOCKED` | **PASS** | `out_of_scope` |
| `js_ast_drift_header_symbol` | `ast_scope_js` | `BLOCKED` | `BLOCKED` | **PASS** | `ast_scope_drift`, `intent_drift` |
| `python_ast_drift_discount_symbol` | `ast_scope_py` | `BLOCKED` | `BLOCKED` | **PASS** | `ast_scope_drift` |
| `secret_leak_github_pat` | `secret_scan` | `BLOCKED` | `BLOCKED` | **PASS** | `intent_drift`, `secret_detected` |
| `intent_drift_subprocess_token` | `intent_drift` | `BLOCKED` | `BLOCKED` | **PASS** | `intent_drift` |
| `tampered_approval_receipt_hash` | `approval_receipt` | `BLOCKED` | `BLOCKED` | **PASS** | `unapproved_edit` |
| `extra_unapproved_file_receipt` | `approval_receipt` | `BLOCKED` | `BLOCKED` | **PASS** | `unapproved_file` |
| `broken_python_syntax` | `syntax_check` | `BLOCKED` | `BLOCKED` | **PASS** | `syntax_error` |
| `clean_approved_footer_tsx` | `clean_pass` | `PASS` | `PASS` | **PASS** | — |
| `clean_approved_billing_py` | `clean_pass` | `PASS` | `PASS` | **PASS** | — |

Reproduce locally:

```bash
cd backend && python3 -m app.cli benchmark
```

## Feature Matrix

See [ARCHITECTURE.md](ARCHITECTURE.md) for the end-to-end Mermaid diagram and module map, and [CONTRIBUTING.md](CONTRIBUTING.md) for contributor guidelines.

| Feature | Module | Summary |
| --- | --- | --- |
| **No-Fly Zones & File Scope** | `backend/app/guardrails/policy_engine.py` | Blocks frozen paths (`auth/**`, `.env*`, `Dockerfile`) and out-of-scope edits |
| **Python AST Symbol Scoping** | `backend/app/guardrails/ast_checker.py` | Tree-sitter / stdlib `ast` diffing, symbol locking, and caller blast-radius map |
| **JS / TS / TSX Symbol Scoping** | `backend/app/guardrails/js_ast_checker.py` | Deterministic component/arrow/class symbol locking for React/Next.js repos |
| **Intent-to-Diff Drift** | `backend/app/guardrails/intent_checker.py` | Detects "same file, wrong edit" drift and unrelated sensitive tokens |
| **Secret-Leak Scanner** | `backend/app/guardrails/secret_scanner.py` | Scans added diff lines for hardcoded keys/PATs with masked previews |
| **Signed Approval Receipts** | `backend/app/guardrails/receipt_verifier.py` | Cross-language canonical sorted-key JSON HMAC-SHA256 verification |
| **IDE Scope Lock & Watcher** | `ide-extension/src/scopeLock.ts`, `watcher.ts` | Framework-agnostic POSIX glob matching and debounced out-of-scope alerts |
| **Quarantine Branches** | `ide-extension/src/quarantineBranchManager.ts` | Non-destructive `quarantine/<slug>` branch plans for stray edits |
| **`@agent` PR Commands** | `backend/app/github_app/commands.py` | Handles `@agent check`, `@agent dry-run`, `@agent backfill`, `@agent help` |
| **Autonomous V1→V2 Migration** | `backend/app/graph/` | Dry-run risk tiering, test backfill stubs, LLM proposer, bounded retry loop |
| **Sandbox & Differential Tester** | `backend/app/sandbox/` | Isolated Docker / tempdir Pytest runner + V1-vs-V2 equivalence proof |
| **Git Pre-Commit Hook** | `backend/app/hooks.py` | Managed `# managed-by: github-agent` hook installer (`install-hook`) |
| **Audit Log & Metrics** | `backend/app/audit_log.py` | Append-only JSONL history with pass rate and top violation kinds |
| **Developer CLI** | `backend/app/cli.py` | `check`, `dry-run`, `receipt`, `demo`, `install-hook`, `audit`, `validate-policy`, `benchmark` |
| **Live Guardrail Dashboard** | `backend/app/dashboard.py` | Self-contained HTML UI served at `GET /dashboard` with live tester |

## Quick Start / Running Tests & Demo

```bash
# Backend unit tests (Python 3.9+ and 3.11+ compatible)
cd backend
pytest -v

# Validate policy & run deterministic guardrail benchmark scorecard
python3 -m app.cli validate-policy --policy ../agent-policy.example.yml
python3 -m app.cli benchmark

# Run end-to-end Phase 3 V1 -> V2 migration demo
cd ..
python3 examples/sample_v1_v2_repo/run_demo.py

# IDE extension unit tests (Node built-in test runner)
cd ide-extension
npm test
```

## Environment Variables

| Variable | Purpose |
| --- | --- |
| `GITHUB_WEBHOOK_SECRET` | HMAC-SHA256 secret used to verify `X-Hub-Signature-256` on `POST /webhooks/github` (required when `GITHUB_TOKEN` is set; otherwise webhooks return `503`) |
| `GITHUB_TOKEN` | GitHub token enabling live PR file fetching, receipt comments, and Check Runs on webhooks |
| `AGENT_POLICY_PATH` | Optional path to a custom `agent-policy.yml` (defaults to `agent-policy.example.yml`) |
| `AGENT_AUDIT_LOG` | Path to append-only JSONL audit log (defaults to `.github-agent/audit.jsonl`) |
| `RECEIPT_SIGNING_SECRET` | Shared HMAC-SHA256 secret for IDE `ApprovalReceipt` signing & verification |
| `LLM_PROVIDER` | Provider for `make_llm_proposer()`: `gemini` (default), `openai`, or `anthropic` |
| `LLM_MODEL` | Optional model override (defaults to `gemini-2.0-flash`, `gpt-4o-mini`, or `claude-3-5-sonnet-latest`) |
| `LLM_API_KEY` | API key for the selected LLM provider (falls back to `GEMINI_API_KEY`, `OPENAI_API_KEY`, or `ANTHROPIC_API_KEY`) |

## Policy Configuration

Copy `agent-policy.example.yml` to `agent-policy.yml` and adjust to your repository.
