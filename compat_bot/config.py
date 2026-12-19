"""Per-repo configuration (``compat.toml``).

Every target repo carries a small ``compat.toml`` describing its module,
version file, docs/badge paths and gate commands. The reusable workflow
reads it through :func:`load_config`.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class GateConfig:
    """Commands that decide green/red. Tests are the source of truth."""

    test: str = "hatch run test-matrix:test"
    typecheck: str = "hatch run typecheck"
    precommit: str = "pre-commit run --all-files"
    coverage_floor: float | None = None
    extra: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class DocsConfig:
    """Files carrying compatibility badges/prose kept in sync with the matrix."""

    readme: str = "README.md"
    index: str = "docs/index.md"
    contributing: str = "CONTRIBUTING.md"


@dataclass(frozen=True)
class PolicyConfig:
    """Merge policy knobs (see plan §5)."""

    auto_merge_minors: bool = False
    dry_run: bool = True
    max_repair_attempts: int = 3
    repair_timeout_minutes: int = 20
    # Files the deterministic editor may touch; anything outside this list in
    # the diff disables auto-merge even for config-only minors.
    allowed_files: list[str] = field(
        default_factory=lambda: [
            "pyproject.toml",
            ".github/workflows/ci.yml",
            "README.md",
            "docs/index.md",
            "CONTRIBUTING.md",
        ]
    )


@dataclass(frozen=True)
class CompatConfig:
    repo: str
    module: str
    version_file: str
    ci_workflow: str = ".github/workflows/ci.yml"
    docs: DocsConfig = field(default_factory=DocsConfig)
    gate: GateConfig = field(default_factory=GateConfig)
    policy: PolicyConfig = field(default_factory=PolicyConfig)
    # Optional per-repo Python floor override used when raising requires-python
    # on EOL drops (defaults to the min Python still in the matrix).
    python_floor: str | None = None
    django_floor: str | None = None

    @property
    def pyproject_path(self) -> str:
        return "pyproject.toml"


def load_config(path: str | Path) -> CompatConfig:
    """Parse ``compat.toml`` into a :class:`CompatConfig`."""
    raw = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    if "repo" not in raw or "module" not in raw or "version_file" not in raw:
        raise ValueError("compat.toml must define repo, module and version_file")

    docs = DocsConfig(**raw.get("docs", {}))
    gate_raw = dict(raw.get("gate", {}))
    gate = GateConfig(**gate_raw)
    policy = PolicyConfig(**raw.get("policy", {}))

    return CompatConfig(
        repo=raw["repo"],
        module=raw["module"],
        version_file=raw["version_file"],
        ci_workflow=raw.get("ci_workflow", ".github/workflows/ci.yml"),
        docs=docs,
        gate=gate,
        policy=policy,
        python_floor=raw.get("python_floor"),
        django_floor=raw.get("django_floor"),
    )
