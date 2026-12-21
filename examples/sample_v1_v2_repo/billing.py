"""Sample V1 billing module targeted for V1-to-V2 migration."""

from __future__ import annotations


def legacy_calculate_tax(amount: float, rate: float) -> float:
    """Compute tax rounded to 2 decimal places (V1 implementation)."""
    if amount < 0 or rate < 0:
        raise ValueError("amount and rate must be non-negative")
    return round(amount * rate, 2)


def format_currency(amount: float) -> str:
    """Format an amount as USD string (intentionally untested for backfill demo)."""
    return f"${amount:,.2f}"
