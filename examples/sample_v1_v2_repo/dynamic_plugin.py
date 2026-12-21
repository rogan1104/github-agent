"""Dynamic plugin loader intentionally using eval/getattr for risk-tier demo."""

from __future__ import annotations

from typing import Any


def load_dynamic_rule(expression: str, context: dict[str, Any]) -> Any:
    """Evaluate a runtime expression (flagged DYNAMIC_RISKY by dry-run)."""
    return eval(expression, {"__builtins__": {}}, context)


def resolve_handler(obj: Any, handler_name: str) -> Any:
    """Dynamically resolve a handler attribute."""
    return getattr(obj, handler_name)
