"""Isolated Pytest execution sandbox (Docker with subprocess tempdir fallback)."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, Field

SandboxBackend = Literal["docker", "subprocess-tempdir"]


class SandboxRunResult(BaseModel):
    """Structured result of running Pytest inside an isolated sandbox."""

    passed: bool
    exit_code: int
    stdout: str = ""
    stderr: str = ""
    backend: SandboxBackend = "subprocess-tempdir"
    duration_seconds: float = Field(default=0.0, ge=0.0)
    timed_out: bool = False


def is_docker_available(timeout_seconds: int = 3) -> bool:
    """Return True only if the Docker CLI is installed and the daemon responds."""
    docker_bin = shutil.which("docker")
    if not docker_bin:
        return False
    try:
        proc = subprocess.run(
            [docker_bin, "info"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout_seconds,
            check=False,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _materialize_repo_files(repo_files: Dict[str, str], target_dir: Path) -> None:
    """Write *repo_files* safely inside *target_dir*, blocking path traversal."""
    root = target_dir.resolve()
    for raw_rel, content in repo_files.items():
        rel_clean = raw_rel.strip().replace("\\", "/")
        while rel_clean.startswith("./"):
            rel_clean = rel_clean[2:]
        if not rel_clean or rel_clean.startswith("/"):
            raise ValueError(f"Unsafe sandbox file path: {raw_rel!r}")
        dest = (root / rel_clean).resolve()
        try:
            dest.relative_to(root)
        except ValueError as exc:
            raise ValueError(f"Sandbox path escapes workspace root: {raw_rel!r}") from exc
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content, encoding="utf-8")


def run_pytest_in_sandbox(
    repo_files: Dict[str, str],
    test_args: Optional[List[str]] = None,
    timeout_seconds: int = 30,
    docker_image: str = "python:3.11-slim",
    prefer_docker: bool = True,
) -> SandboxRunResult:
    """Run ``pytest`` against *repo_files* in an isolated temp workspace.

    Uses a locked-down Docker container (``--network=none``, bounded memory/CPU)
    when ``prefer_docker`` is True and the Docker daemon is reachable. Otherwise
    falls back cleanly to ``sys.executable -m pytest`` inside the temp directory
    with timeout enforcement.
    """
    args = list(test_args) if test_args is not None else ["-q"]
    use_docker = prefer_docker and is_docker_available()
    backend: SandboxBackend = "docker" if use_docker else "subprocess-tempdir"

    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="github-agent-sandbox-") as tmp_dir:
        tmp_path = Path(tmp_dir)
        _materialize_repo_files(repo_files, tmp_path)

        if use_docker:
            cmd = [
                "docker",
                "run",
                "--rm",
                "--network=none",
                "--memory=512m",
                "--cpus=1.0",
                "-v",
                f"{tmp_path.resolve()}:/workspace",
                "-w",
                "/workspace",
                docker_image,
                "python",
                "-m",
                "pytest",
                *args,
            ]
        else:
            cmd = [sys.executable, "-m", "pytest", *args]

        try:
            proc = subprocess.run(
                cmd,
                cwd=str(tmp_path),
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                check=False,
            )
            elapsed = round(time.monotonic() - start, 4)
            return SandboxRunResult(
                passed=(proc.returncode == 0),
                exit_code=proc.returncode,
                stdout=proc.stdout,
                stderr=proc.stderr,
                backend=backend,
                duration_seconds=elapsed,
                timed_out=False,
            )
        except subprocess.TimeoutExpired as exc:
            elapsed = round(time.monotonic() - start, 4)
            stdout_str = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            stderr_str = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
            return SandboxRunResult(
                passed=False,
                exit_code=-1,
                stdout=stdout_str,
                stderr=stderr_str or f"Sandbox pytest timed out after {timeout_seconds}s.",
                backend=backend,
                duration_seconds=elapsed,
                timed_out=True,
            )
