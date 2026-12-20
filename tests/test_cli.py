"""Config loading + CLI wiring tests (no network: detect is monkeypatched)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from compat_bot.cli import main
from compat_bot.config import load_config

from .conftest import FIXTURES


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A fake target repo assembled from the generic-links fixtures."""
    for name in ("pyproject.toml", "README.md", "CONTRIBUTING.md"):
        (tmp_path / name).write_text((FIXTURES / "generic_links" / name).read_text())
    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    (tmp_path / ".github" / "workflows" / "ci.yml").write_text((FIXTURES / "generic_links" / "ci.yml").read_text())
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "index.md").write_text((FIXTURES / "generic_links" / "index.md").read_text())
    (tmp_path / "compat.toml").write_text(
        'repo = "matagus/django-generic-links"\n'
        'module = "generic_links"\n'
        'version_file = "generic_links/__init__.py"\n'
        "[policy]\ndry_run = false\nauto_merge_minors = true\n"
    )
    return tmp_path


class TestConfig:
    def test_load_template(self):
        cfg = load_config(Path(__file__).parent.parent / "templates" / "compat.toml")
        assert cfg.repo == "matagus/django-generic-links"
        assert cfg.gate.coverage_floor == 90.0
        assert cfg.policy.dry_run is True
        assert cfg.policy.auto_merge_minors is False

    def test_missing_required_keys(self, tmp_path):
        p = tmp_path / "compat.toml"
        p.write_text('repo = "x"\n')
        with pytest.raises(ValueError, match="module"):
            load_config(p)

    def test_defaults(self, tmp_path):
        p = tmp_path / "compat.toml"
        p.write_text('repo = "x"\nmodule = "x"\nversion_file = "x/__init__.py"\n')
        cfg = load_config(p)
        assert cfg.ci_workflow == ".github/workflows/ci.yml"
        assert cfg.gate.test == "hatch run test-matrix:test"


class TestCli:
    def test_edit_dry_run_writes_nothing(self, repo, capsys):
        plan = {
            "adds_django": [{"version": "6.2", "pythons": ["3.12", "3.13", "3.14", "3.15"]}],
            "adds_python": [],
            "drops_django": [],
            "drops_python": [],
        }
        (repo / "plan.json").write_text(json.dumps(plan))
        before = (repo / "pyproject.toml").read_text()
        rc = main(["edit", "--repo-dir", str(repo), "--plan", str(repo / "plan.json"), "--dry-run"])
        assert rc == 0
        out = json.loads(capsys.readouterr().out)
        assert "pyproject.toml" in out["changed"]
        assert (repo / "pyproject.toml").read_text() == before

    def test_edit_applies_and_bumps(self, repo, monkeypatch, capsys):
        plan = {
            "adds_django": [{"version": "6.2", "pythons": ["3.12", "3.13", "3.14", "3.15"]}],
            "adds_python": [],
            "drops_django": [],
            "drops_python": [],
        }
        (repo / "plan.json").write_text(json.dumps(plan))
        calls = []

        def fake_bump(repo_dir, kind, **kwargs):
            calls.append(kind)
            from compat_bot.gate import CommandResult

            return CommandResult(command=f"hatch version {kind}", exit_code=0, output="")

        monkeypatch.setattr("compat_bot.cli.bump_version", fake_bump)
        rc = main(["edit", "--repo-dir", str(repo), "--plan", str(repo / "plan.json")])
        assert rc == 0
        assert calls == ["minor"]
        assert "Framework :: Django :: 6.2" in (repo / "pyproject.toml").read_text()
        assert '"6.2"' in (repo / ".github" / "workflows" / "ci.yml").read_text()

    def test_edit_breaking_bumps_major(self, repo, monkeypatch):
        plan = {
            "adds_django": [],
            "adds_python": [],
            "drops_django": [{"version": "4.2", "eol": "2026-04-07"}],
            "drops_python": [],
        }
        (repo / "plan.json").write_text(json.dumps(plan))
        calls = []

        def fake_bump(repo_dir, kind, **kwargs):
            calls.append(kind)
            from compat_bot.gate import CommandResult

            return CommandResult(command="", exit_code=0, output="")

        monkeypatch.setattr("compat_bot.cli.bump_version", fake_bump)
        assert main(["edit", "--repo-dir", str(repo), "--plan", str(repo / "plan.json")]) == 0
        assert calls == ["major"]

    def test_pr_body_auto_merge(self, repo, capsys):
        plan = {
            "adds_django": [{"version": "6.2", "pythons": ["3.12"]}],
            "adds_python": [],
            "drops_django": [],
            "drops_python": [],
        }
        (repo / "plan.json").write_text(json.dumps(plan))
        (repo / "gate.json").write_text(json.dumps({"green": True, "failed": [], "coverage": 95.0}))
        rc = main(
            [
                "pr-body",
                "--repo-dir",
                str(repo),
                "--plan",
                str(repo / "plan.json"),
                "--gate-report",
                str(repo / "gate.json"),
                "--changed",
                "pyproject.toml,README.md",
            ]
        )
        assert rc == 0
        out = json.loads(capsys.readouterr().out)
        assert out["kind"] == "auto-merge"
        assert out["should_open_pr"] is True
        assert "Add Django 6.2" in out["body"]
        assert "✅ `hatch run test-matrix:test`" in out["body"]
        assert "Coverage: 95.0%" in out["body"]

    def test_pr_body_red_shows_failed_command(self, repo, capsys):
        plan = {
            "adds_django": [{"version": "6.2", "pythons": ["3.12"]}],
            "adds_python": [],
            "drops_django": [],
            "drops_python": [],
        }
        (repo / "plan.json").write_text(json.dumps(plan))
        (repo / "gate.json").write_text(
            json.dumps({"green": False, "failed": ["hatch run test-matrix:test"], "logs_tail": "boom"})
        )
        rc = main(
            [
                "pr-body",
                "--repo-dir",
                str(repo),
                "--plan",
                str(repo / "plan.json"),
                "--gate-report",
                str(repo / "gate.json"),
                "--changed",
                "pyproject.toml",
            ]
        )
        assert rc == 0
        out = json.loads(capsys.readouterr().out)
        assert out["kind"] == "needs-human"
        assert out["draft"] is True
        assert "❌ `hatch run test-matrix:test`" in out["body"]

    def test_detect_uses_injected_source(self, repo, monkeypatch, capsys):
        from compat_bot.detect import Cycle

        cycles = [Cycle.from_api(r) for r in json.loads((FIXTURES / "django_cycles.json").read_text())]
        pcycles = [Cycle.from_api(r) for r in json.loads((FIXTURES / "python_cycles.json").read_text())]

        class FakeSource:
            def django_cycles(self):
                return cycles

            def python_cycles(self):
                return pcycles

        monkeypatch.setattr("compat_bot.cli.HttpSource", FakeSource)
        rc = main(["detect", "--repo-dir", str(repo)])
        assert rc == 0
        out = json.loads(capsys.readouterr().out)
        # generic-links fixture supports up to 6.1; EOL 4.2/5.0/5.1 → drops
        assert [d["version"] for d in out["drops_django"]] == ["4.2", "5.0", "5.1"]
        assert out["breaking"] is True
