"""Verification sandbox and differential testing package."""

from .differential_tester import (
    DifferentialTestResult,
    TestVector,
    VectorComparison,
    run_differential_test,
)
from .docker_runner import (
    SandboxRunResult,
    is_docker_available,
    run_pytest_in_sandbox,
)

__all__ = [
    "DifferentialTestResult",
    "SandboxRunResult",
    "TestVector",
    "VectorComparison",
    "is_docker_available",
    "run_differential_test",
    "run_pytest_in_sandbox",
]
