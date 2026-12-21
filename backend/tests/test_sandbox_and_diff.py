"""Unit tests for the verification sandbox runner and differential tester."""

from __future__ import annotations

import pytest

from app.sandbox import (
    TestVector,
    run_differential_test,
    run_pytest_in_sandbox,
)


def test_run_pytest_in_sandbox_pass():
    repo_files = {
        "calc.py": "def add(a, b):\n    return a + b\n",
        "test_calc.py": "from calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n",
    }
    res = run_pytest_in_sandbox(repo_files, prefer_docker=False, timeout_seconds=15)
    assert res.passed is True
    assert res.exit_code == 0
    assert res.backend == "subprocess-tempdir"
    assert res.timed_out is False


def test_run_pytest_in_sandbox_fail():
    repo_files = {
        "calc.py": "def add(a, b):\n    return a - b\n",
        "test_calc.py": "from calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n",
    }
    res = run_pytest_in_sandbox(repo_files, prefer_docker=False, timeout_seconds=15)
    assert res.passed is False
    assert res.exit_code != 0
    assert "AssertionError" in res.stdout or "assert -1 == 5" in res.stdout


def test_run_pytest_in_sandbox_rejects_path_traversal():
    with pytest.raises(ValueError):
        run_pytest_in_sandbox({"../escape.py": "x = 1\n"}, prefer_docker=False)


def test_run_differential_test_proves_equivalence():
    v1 = (
        "def compute(amount, rate):\n"
        "    if amount < 0:\n"
        "        raise ValueError('negative')\n"
        "    return round(amount * rate, 2)\n"
    )
    v2 = (
        "from decimal import Decimal, ROUND_HALF_EVEN\n"
        "def compute(amount, rate):\n"
        "    if amount < 0:\n"
        "        raise ValueError('negative')\n"
        "    return float((Decimal(str(amount)) * Decimal(str(rate))).quantize(Decimal('0.01'), rounding=ROUND_HALF_EVEN))\n"
    )
    vectors = [
        TestVector(name="std", args=[100.0, 0.08]),
        TestVector(name="retail", args=[49.99, 0.1]),
        TestVector(name="neg", args=[-1.0, 0.1]),
    ]
    res = run_differential_test(v1, v2, "compute", vectors)
    assert res.equivalent is True
    assert res.total_vectors == 3
    assert res.matched_vectors == 3
    assert res.mismatches == []


def test_run_differential_test_catches_subtle_drift():
    v1 = "def compute(x):\n    return round(x, 2)\n"
    v2 = "def compute(x):\n    return round(x + 0.01, 2)\n"
    vectors = [
        TestVector(name="zero", args=[0.0]),
        TestVector(name="ten", args=[10.5]),
    ]
    res = run_differential_test(v1, v2, "compute", vectors)
    assert res.equivalent is False
    assert res.total_vectors == 2
    assert res.matched_vectors == 0
    assert len(res.mismatches) == 2
    assert res.mismatches[0].v1_output == 0.0
    assert res.mismatches[0].v2_output == 0.01
