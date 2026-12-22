# Contributing to GitHub Agent

Thank you for contributing! GitHub Agent is built around **deterministic guardrails**: AI models may propose edits freely, but strict, unit-tested checks control what changes are allowed and merged.

## Local Verification Commands

```bash
# Backend unit tests (Python 3.9+ and 3.11+ compatible)
cd backend
pytest -v

# Validate the example policy configuration
python3 -m app.cli validate-policy --policy ../agent-policy.example.yml

# Run the deterministic guardrail benchmark scorecard
python3 -m app.cli benchmark

# IDE extension unit tests (Node built-in test runner, zero npm installs)
cd ../ide-extension
npm test
```

## Coding Conventions

- Use `from __future__ import annotations` and Pydantic v2 models across `backend/app/`.
- Keep guardrail evaluation deterministic, side-effect free, and thoroughly unit-tested.
- Configuration errors must fail fast (`FileNotFoundError` / `ValueError`), never silently become per-file violations.
- Keep `ide-extension/src/*.ts` core modules free of direct `vscode` imports (isolate VS Code API usage inside `extension.ts`).
- Do not add heavy required dependencies when stdlib, `pydantic`, `pyyaml`, or `httpx` suffices.

## Commit Style

Use Conventional Commits: `feat: ...`, `fix: ...`, `docs: ...`, `test: ...`, `chore: ...`.
