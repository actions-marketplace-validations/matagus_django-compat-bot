"""Gate runner tests with an injected fake command runner (no real hatch)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from compat_bot.config import CompatConfig, GateConfig
from compat_bot.gate import CommandResult, bump_version, gate_commands, read_coverage, run_gate


def _config(**gate_kwargs) -> CompatConfig:
    return CompatConfig(repo="matagus/x", module="x", version_file="x/__init__.py", gate=GateConfig(**gate_kwargs))


class FakeRunner:
    def __init__(self, failures: set[str] | None = None):
        self.failures = failures or set()
        self.calls: list[str] = []

    def __call__(self, command: str, cwd: Path, timeout: int = 1800) -> CommandResult:
        self.calls.append(command)
        ok = command not in self.failures
        return CommandResult(command=command, exit_code=0 if ok else 1, output=f"output of {command}")


class TestGate:
    def test_green_runs_all_commands(self, tmp_path):
        runner = FakeRunner()
        report = run_gate(_config(), tmp_path, runner=runner)
        assert report.green
        assert runner.calls == [
            "hatch run test-matrix:test",
            "hatch run typecheck",
            "pre-commit run --all-files",
        ]

    def test_red_stops_at_first_failure(self, tmp_path):
        runner = FakeRunner(failures={"hatch run test-matrix:test"})
        report = run_gate(_config(), tmp_path, runner=runner)
        assert not report.green
        assert report.failed_commands == ["hatch run test-matrix:test"]
        assert runner.calls == ["hatch run test-matrix:test"]

    def test_extra_commands_included(self, tmp_path):
        runner = FakeRunner()
        cfg = _config(extra=["bash scripts/ci-databases.sh"])
        run_gate(cfg, tmp_path, runner=runner)
        assert runner.calls[-1] == "bash scripts/ci-databases.sh"

    def test_coverage_floor_enforced(self, tmp_path):
        (tmp_path / "coverage.json").write_text(json.dumps({"totals": {"percent_covered": 89.5}}))
        report = run_gate(_config(coverage_floor=90.0), tmp_path, runner=FakeRunner())
        assert not report.green
        assert report.coverage == 89.5

    def test_coverage_above_floor_green(self, tmp_path):
        (tmp_path / "coverage.json").write_text(json.dumps({"totals": {"percent_covered": 95.0}}))
        report = run_gate(_config(coverage_floor=90.0), tmp_path, runner=FakeRunner())
        assert report.green

    def test_logs_tail_bounded(self, tmp_path):
        report = run_gate(_config(), tmp_path, runner=FakeRunner())
        tail = report.logs_tail(max_chars=50)
        assert len(tail) <= 50

    def test_gate_commands_skips_blank(self):
        cfg = _config(precommit="  ")
        assert "pre-commit run --all-files" not in gate_commands(cfg)


class TestReadCoverage:
    def test_missing_file(self, tmp_path):
        assert read_coverage(tmp_path) is None

    def test_malformed(self, tmp_path):
        (tmp_path / "coverage.json").write_text("{}")
        assert read_coverage(tmp_path) is None


class TestBumpVersion:
    def test_minor(self, tmp_path):
        runner = FakeRunner()
        result = bump_version(tmp_path, "minor", runner=runner)
        assert result.ok
        assert runner.calls == ["hatch version minor"]

    def test_major(self, tmp_path):
        runner = FakeRunner()
        bump_version(tmp_path, "major", runner=runner)
        assert runner.calls == ["hatch version major"]

    def test_rejects_unknown_kind(self, tmp_path):
        with pytest.raises(ValueError):
            bump_version(tmp_path, "mega", runner=FakeRunner())
