"""Isolated V1-vs-V2 differential equivalence tester."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

_HARNESS_CODE = """
import importlib.util
import json
import sys

module_path = sys.argv[1]
func_name = sys.argv[2]
vectors = json.loads(sys.argv[3])

spec = importlib.util.spec_from_file_location("target_mod", module_path)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
fn = getattr(mod, func_name)

results = []
for vec in vectors:
    try:
        val = fn(*vec.get("args", []), **vec.get("kwargs", {}))
        results.append({"name": vec["name"], "ok": True, "value": val, "type": type(val).__name__})
    except Exception as exc:
        results.append({
            "name": vec["name"],
            "ok": False,
            "exc_type": type(exc).__name__,
            "exc_msg": str(exc),
        })

print(json.dumps(results))
"""


class TestVector(BaseModel):
    """A single named input vector for differential comparison."""

    __test__ = False

    name: str
    args: List[Any] = Field(default_factory=list)
    kwargs: Dict[str, Any] = Field(default_factory=dict)


class VectorComparison(BaseModel):
    """Comparison outcome for one test vector."""

    name: str
    matched: bool
    v1_output: Any = None
    v2_output: Any = None
    error: Optional[str] = None


class DifferentialTestResult(BaseModel):
    """Aggregated equivalence proof across all test vectors."""

    equivalent: bool
    total_vectors: int = Field(ge=0)
    matched_vectors: int = Field(ge=0)
    mismatches: List[VectorComparison] = Field(default_factory=list)


def _execute_module_vectors(
    module_path: Path,
    harness_path: Path,
    function_name: str,
    vectors: List[TestVector],
    timeout_seconds: int,
) -> tuple[Optional[List[Dict[str, Any]]], Optional[str]]:
    payload = json.dumps([v.model_dump() for v in vectors])
    try:
        proc = subprocess.run(
            [sys.executable, str(harness_path), str(module_path), function_name, payload],
            cwd=str(module_path.parent),
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return None, f"Execution timed out after {timeout_seconds}s"

    if proc.returncode != 0:
        return None, (proc.stderr or proc.stdout or f"Exit code {proc.returncode}").strip()

    try:
        parsed = json.loads(proc.stdout.strip().splitlines()[-1])
        return parsed, None
    except (IndexError, json.JSONDecodeError) as exc:
        return None, f"Failed to parse harness output: {exc}"


def _outputs_strictly_equal(v1_entry: Dict[str, Any], v2_entry: Dict[str, Any]) -> bool:
    if v1_entry.get("ok") != v2_entry.get("ok"):
        return False
    if v1_entry.get("ok"):
        return (
            v1_entry.get("type") == v2_entry.get("type")
            and v1_entry.get("value") == v2_entry.get("value")
        )
    return (
        v1_entry.get("exc_type") == v2_entry.get("exc_type")
        and v1_entry.get("exc_msg") == v2_entry.get("exc_msg")
    )


def _format_entry(entry: Dict[str, Any]) -> Any:
    if entry.get("ok"):
        return entry.get("value")
    return {"exception": entry.get("exc_type"), "message": entry.get("exc_msg")}


def run_differential_test(
    v1_source: str,
    v2_source: str,
    function_name: str,
    vectors: List[TestVector],
    timeout_seconds: int = 10,
) -> DifferentialTestResult:
    """Execute V1 and V2 implementations in isolated subprocesses and compare outputs.

    Compares return values (including exact type) and raised exceptions strictly.
    """
    with tempfile.TemporaryDirectory(prefix="github-agent-diff-") as tmp_dir:
        tmp_path = Path(tmp_dir)
        harness_path = tmp_path / "_harness.py"
        v1_path = tmp_path / "v1_mod.py"
        v2_path = tmp_path / "v2_mod.py"

        harness_path.write_text(_HARNESS_CODE, encoding="utf-8")
        v1_path.write_text(v1_source, encoding="utf-8")
        v2_path.write_text(v2_source, encoding="utf-8")

        v1_results, v1_err = _execute_module_vectors(
            v1_path, harness_path, function_name, vectors, timeout_seconds
        )
        v2_results, v2_err = _execute_module_vectors(
            v2_path, harness_path, function_name, vectors, timeout_seconds
        )

        if v1_err or v2_err or v1_results is None or v2_results is None:
            err_msg = "; ".join(
                part
                for part in [
                    f"v1: {v1_err}" if v1_err else "",
                    f"v2: {v2_err}" if v2_err else "",
                ]
                if part
            )
            mismatches = [
                VectorComparison(
                    name=vec.name,
                    matched=False,
                    v1_output=None,
                    v2_output=None,
                    error=err_msg,
                )
                for vec in vectors
            ]
            return DifferentialTestResult(
                equivalent=False,
                total_vectors=len(vectors),
                matched_vectors=0,
                mismatches=mismatches,
            )

        matched = 0
        mismatches: List[VectorComparison] = []
        for vec, r1, r2 in zip(vectors, v1_results, v2_results):
            if _outputs_strictly_equal(r1, r2):
                matched += 1
            else:
                mismatches.append(
                    VectorComparison(
                        name=vec.name,
                        matched=False,
                        v1_output=_format_entry(r1),
                        v2_output=_format_entry(r2),
                        error="Output mismatch between V1 and V2.",
                    )
                )

        return DifferentialTestResult(
            equivalent=(len(mismatches) == 0),
            total_vectors=len(vectors),
            matched_vectors=matched,
            mismatches=mismatches,
        )
