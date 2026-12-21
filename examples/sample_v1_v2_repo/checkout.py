"""Sample checkout module importing billing.py (triggers Caller Impact Map)."""

from __future__ import annotations

from billing import legacy_calculate_tax


def compute_order_total(subtotal: float, tax_rate: float) -> float:
    """Return subtotal plus tax computed by billing.legacy_calculate_tax."""
    tax = legacy_calculate_tax(subtotal, tax_rate)
    return round(subtotal + tax, 2)
