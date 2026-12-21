"""Basic unit tests for billing.py."""

from __future__ import annotations

import pytest

from billing import legacy_calculate_tax


def test_legacy_calculate_tax_standard():
    assert legacy_calculate_tax(100.0, 0.08) == 8.0
    assert legacy_calculate_tax(49.99, 0.1) == 5.0


def test_legacy_calculate_tax_zero():
    assert legacy_calculate_tax(0.0, 0.07) == 0.0


def test_legacy_calculate_tax_negative_raises():
    with pytest.raises(ValueError):
        legacy_calculate_tax(-10.0, 0.05)
