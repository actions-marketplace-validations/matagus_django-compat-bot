"""Merge-policy decision tests (plan §5) — the guardrails that must never slip."""

from __future__ import annotations

from datetime import date

from compat_bot.config import CompatConfig, PolicyConfig
from compat_bot.detect import AddDjango, ChangePlan, DropDjango
from compat_bot.gate import CommandResult, GateReport
from compat_bot.pr import PrKind, decide_pr, diff_within_allowed, merge_commands, render_pr_body

ALLOWED = ["pyproject.toml", ".github/workflows/ci.yml", "README.md", "docs/index.md", "CONTRIBUTING.md"]


def _config(**policy_kwargs) -> CompatConfig:
    defaults = {"dry_run": False, "auto_merge_minors": True}
    defaults.update(policy_kwargs)
    return CompatConfig(repo="matagus/x", module="x", version_file="x/__init__.py", policy=PolicyConfig(**defaults))


def _minor_plan() -> ChangePlan:
    return ChangePlan(adds_django=[AddDjango(version="6.2", pythons=["3.12", "3.13"])])


def _breaking_plan() -> ChangePlan:
    return ChangePlan(drops_django=[DropDjango(version="4.2", eol=date(2026, 4, 7))])


def _gate(green: bool) -> GateReport:
    return GateReport(results=[CommandResult(command="tests", exit_code=0 if green else 1, output="log")])


def _decide(plan=None, gate=None, paths=None, agent=False, config=None, dry_run=None):
    return decide_pr(
        config=config or _config(),
        plan=plan if plan is not None else _minor_plan(),
        gate=gate if gate is not None else _gate(True),
        changed_paths=paths if paths is not None else ALLOWED[:2],
        agent_touched=agent,
        dry_run=dry_run,
    )


class TestPolicy:
    def test_config_only_minor_green_auto_merges(self):
        d = _decide()
        assert d.kind is PrKind.AUTO_MERGE
        assert not d.draft
        assert merge_commands(d, 7) == ["gh pr merge 7 --auto --squash"]

    def test_auto_merge_disabled_goes_to_review(self):
        d = _decide(config=_config(auto_merge_minors=False))
        assert d.kind is PrKind.REVIEW

    def test_breaking_never_auto_merges_even_when_green(self):
        d = _decide(plan=_breaking_plan())
        assert d.kind is PrKind.REVIEW
        assert "breaking" in d.labels
        assert not d.draft

    def test_agent_touched_never_auto_merges(self):
        d = _decide(agent=True)
        assert d.kind is PrKind.REVIEW
        assert "agent-assisted" in d.labels

    def test_red_is_draft_needs_human(self):
        d = _decide(gate=_gate(False))
        assert d.kind is PrKind.NEEDS_HUMAN
        assert d.draft
        assert "needs-human" in d.labels

    def test_diff_outside_allowed_forces_review(self):
        d = _decide(paths=["pyproject.toml", "generic_links/models.py"])
        assert d.kind is PrKind.REVIEW
        assert any("outside" in r for r in d.reasons)

    def test_dry_run_opens_nothing(self):
        d = _decide(dry_run=True)
        assert d.kind is PrKind.DRY_RUN
        assert not d.should_open_pr

    def test_policy_dry_run_default(self):
        d = _decide(config=_config(dry_run=True))
        assert d.kind is PrKind.DRY_RUN

    def test_empty_plan_no_pr(self):
        d = _decide(plan=ChangePlan())
        assert d.kind is PrKind.DRY_RUN
        assert not d.should_open_pr

    def test_missing_gate_is_not_green(self):
        d = decide_pr(
            config=_config(),
            plan=_minor_plan(),
            gate=None,
            changed_paths=ALLOWED[:1],
            agent_touched=False,
        )
        assert d.kind is PrKind.NEEDS_HUMAN


class TestDiffAllowed:
    def test_glob_patterns(self):
        assert diff_within_allowed(["docs/index.md"], ["docs/*.md"])
        assert not diff_within_allowed(["docs/other.rst"], ["docs/*.md"])

    def test_empty_diff_allowed(self):
        assert diff_within_allowed([], ALLOWED)


class TestPrBody:
    def test_contains_changes_results_and_audit(self):
        d = _decide()
        body = render_pr_body(
            plan=_minor_plan(),
            gate=_gate(True),
            decision=d,
            agent_cost_usd=0.1234,
            agent_attempts=2,
            run_url="https://example/run/1",
        )
        assert "Add Django 6.2" in body
        assert "✅ `tests`" in body
        assert "$0.1234" in body
        assert "Attempts: 2" in body
        assert "django-compat-bot" in body
        assert "https://example/run/1" in body

    def test_red_body_includes_untrusted_logs(self):
        d = _decide(gate=_gate(False))
        body = render_pr_body(plan=_minor_plan(), gate=_gate(False), decision=d)
        assert "❌" in body
        assert "untrusted" in body.lower()

    def test_dry_run_body_notes_gate_not_run(self):
        d = _decide(dry_run=True)
        body = render_pr_body(plan=_minor_plan(), gate=None, decision=d)
        assert "gate not run" in body
