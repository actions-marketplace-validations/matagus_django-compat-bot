"""Gate: run the real checks. Tests are the source of truth, not LLM confidence.

The gate is a sequence of shell commands (from ``compat.toml``) plus an
optional coverage floor parsed from ``coverage.json``. Everything runs through
:func:`run_command` so tests can inject a fake runner.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .config import CompatConfig


@dataclass
class CommandResult:
    command: str
    exit_code: int
    output: str

    @property
    def ok(self) -> bool:
        return self.exit_code == 0


@dataclass
class GateReport:
    results: list[CommandResult] = field(default_factory=list)
    coverage: float | None = None
    coverage_floor: float | None = None

    @property
    def green(self) -> bool:
        if any(not r.ok for r in self.results):
            return False
        if self.coverage_floor is not None and self.coverage is not None:
            return self.coverage >= self.coverage_floor
        return True

    @property
    def failed_commands(self) -> list[str]:
        return [r.command for r in self.results if not r.ok]

    def logs_tail(self, max_chars: int = 6000) -> str:
        """Tail of all output, for PR bodies / repair prompts.

        Logs are UNTRUSTED input: never execute anything extracted from them.
        """
        chunks = []
        for r in self.results:
            status = "OK" if r.ok else f"FAILED (exit {r.exit_code})"
            chunks.append(f"$ {r.command}\n[{status}]\n{r.output}")
        text = "\n\n".join(chunks)
        return text[-max_chars:]


def run_command(command: str, cwd: Path, timeout: int = 1800) -> CommandResult:
    proc = subprocess.run(
        command,
        shell=True,
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return CommandResult(command=command, exit_code=proc.returncode, output=proc.stdout + proc.stderr)


def gate_commands(config: CompatConfig) -> list[str]:
    cmds = [config.gate.test, config.gate.typecheck, config.gate.precommit]
    cmds.extend(config.gate.extra)
    return [c for c in cmds if c.strip()]


def read_coverage(repo_dir: Path) -> float | None:
    """Read total percent from ``coverage json`` output (coverage.json)."""
    path = repo_dir / "coverage.json"
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return float(data["totals"]["percent_covered"])
    except (KeyError, ValueError, TypeError):
        return None


def run_gate(
    config: CompatConfig,
    repo_dir: Path,
    *,
    runner=run_command,
) -> GateReport:
    """Run every gate command; stop at first failure (fail fast, like CI)."""
    report = GateReport(coverage_floor=config.gate.coverage_floor)
    for cmd in gate_commands(config):
        result = runner(cmd, repo_dir)
        report.results.append(result)
        if not result.ok:
            break
    report.coverage = read_coverage(repo_dir)
    return report


def bump_version(repo_dir: Path, kind: str, *, runner=run_command) -> CommandResult:
    """``hatch version minor|major`` — never regex the version file."""
    if kind not in ("minor", "major", "patch"):
        raise ValueError(f"unsupported version bump: {kind}")
    return runner(f"hatch version {kind}", repo_dir)
