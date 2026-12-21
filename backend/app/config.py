"""Policy configuration loader using Pydantic v2 models.

Defines strict schemas for `agent-policy.yml`:
- GuardrailsConfig: runtime guardrail settings (retries, receipts, PR drafts, override labels)
- ScopeRule: named scope with allowed path globs and optional symbols
- MigrationRule: V1-to-V2 migration transformation rules
- AgentPolicy: top-level policy document

Provides `load_policy(path)` to load and validate a policy YAML file.
"""

from typing import List, Optional, Union

from pathlib import Path

import yaml
from pydantic import BaseModel, Field


class GuardrailsConfig(BaseModel):
    """Guardrail settings controlling behavior of the agent engine."""

    max_retries: int = Field(default=3, ge=0, description="Max self-healing retry attempts")
    require_approval_receipt: bool = Field(default=True, description="Require signed approval receipts on commits")
    require_draft_pr: bool = Field(default=True, description="Require PRs to be created as drafts")
    allow_no_fly_override_label: str = Field(
        default="override-no-fly-zone",
        description="GitHub label that permits no-fly zone overrides",
    )


class ScopeRule(BaseModel):
    """A named scope rule defining which paths/symbols may be edited."""

    name: str = Field(..., description="Unique scope identifier")
    allowed_paths: List[str] = Field(default_factory=list, description="Glob patterns for allowed file paths")
    allowed_symbols: List[str] = Field(default_factory=list, description="Optional list of allowed symbol names")
    intent: Optional[str] = Field(default=None, description="Human-readable description of the scope intent")


class MigrationRule(BaseModel):
    """A V1-to-V2 migration transformation rule."""

    name: str = Field(..., description="Unique migration rule name")
    source_pattern: str = Field(..., description="Glob or path pattern for source (V1) files")
    target_pattern: str = Field(..., description="Glob or path pattern for target (V2) files")
    file_globs: List[str] = Field(default_factory=lambda: ["**/*.py"], description="File globs this rule applies to")
    description: Optional[str] = Field(default=None, description="Human-readable migration description")


class AgentPolicy(BaseModel):
    """Top-level agent policy document."""

    version: str = Field(default="1.0", description="Policy schema version")
    no_fly_zones: List[str] = Field(default_factory=list, description="Glob patterns for permanently frozen paths")
    allowed_scopes: List[ScopeRule] = Field(default_factory=list, description="Named scope rules")
    migration_rules: List[MigrationRule] = Field(default_factory=list, description="V1-to-V2 migration rules")
    guardrails: GuardrailsConfig = Field(default_factory=GuardrailsConfig, description="Guardrail runtime settings")


def load_policy(path: Union[str, Path]) -> AgentPolicy:
    """Load and validate a policy YAML file into an `AgentPolicy` model.

    Args:
        path: Path to the `agent-policy.yml` file.

    Returns:
        A validated `AgentPolicy` instance.

    Raises:
        FileNotFoundError: If the policy file does not exist.
        ValueError: If the YAML is invalid or fails schema validation.
    """
    policy_path = Path(path)

    if not policy_path.is_file():
        raise FileNotFoundError(f"Policy file not found: {policy_path}")

    try:
        with policy_path.open("r", encoding="utf-8") as f:
            raw = yaml.safe_load(f)
    except yaml.YAMLError as exc:
        raise ValueError(f"Invalid YAML in policy file {policy_path}: {exc}") from exc

    if raw is None:
        raise ValueError(f"Policy file {policy_path} is empty")

    try:
        return AgentPolicy.model_validate(raw)
    except Exception as exc:
        raise ValueError(f"Policy schema validation failed for {policy_path}: {exc}") from exc
