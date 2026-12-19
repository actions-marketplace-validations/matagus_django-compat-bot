"""PR & merge policy (plan §5). Pure decision logic + body rendering.

Policy:
- config-only minor + gate green + diff restricted to allowed files
  → auto-merge (``gh pr merge --auto --squash``), only when enabled.
- major / EOL drop / agent-touched → ready PR for human review.
- still red after bounded repair attempts → draft PR + ``needs-human``.
- dry-run (pilot default) → no PR at all; print the plan and diff.
"""

from __future__ import annotations

import fnmatch
from dataclasses import dataclass, field
from enum import StrEnum

from .config import CompatConfig
from .detect import ChangePlan
from .gate import GateReport


class PrKind(StrEnum):
    DRY_RUN = "dry-run"
    AUTO_MERGE = "auto-merge"
    REVIEW = "review"
    NEEDS_HUMAN = "needs-human"


@dataclass
class PrDecision:
    kind: PrKind
    branch: str
    title: str
    labels: list[str] = field(default_factory=list)
    draft: bool = False
    reasons: list[str] = field(default_factory=list)

    @property
    def should_open_pr(self) -> bool:
        return self.kind is not PrKind.DRY_RUN


def diff_within_allowed(changed_paths: list[str], allowed: list[str]) -> bool:
    return all(any(fnmatch.fnmatch(p, pattern) for pattern in allowed) for p in changed_paths)


def decide_pr(
    *,
    config: CompatConfig,
    plan: ChangePlan,
    gate: GateReport | None,
    changed_paths: list[str],
    agent_touched: bool,
    dry_run: bool | None = None,
) -> PrDecision:
    """Decide what kind of PR (if any) this run produces."""
    effective_dry_run = config.policy.dry_run if dry_run is None else dry_run
    branch = plan.branch_name()
    title = plan.title()

    if plan.empty:
        return PrDecision(kind=PrKind.DRY_RUN, branch=branch, title=title, reasons=["no changes detected"])

    if effective_dry_run:
        return PrDecision(kind=PrKind.DRY_RUN, branch=branch, title=title, reasons=["dry-run mode"])

    green = gate is not None and gate.green

    if not green:
        return PrDecision(
            kind=PrKind.NEEDS_HUMAN,
            branch=branch,
            title=title,
            labels=["needs-human"],
            draft=True,
            reasons=["gate still red after repair attempts"],
        )

    labels = ["compat"]
    if agent_touched:
        labels.append("agent-assisted")

    if plan.breaking:
        return PrDecision(
            kind=PrKind.REVIEW,
            branch=branch,
            title=title,
            labels=[*labels, "breaking"],
            reasons=["EOL drop raises floors — human review required"],
        )

    if agent_touched:
        return PrDecision(
            kind=PrKind.REVIEW,
            branch=branch,
            title=title,
            labels=labels,
            reasons=["agent touched code — never auto-merge"],
        )

    if not diff_within_allowed(changed_paths, config.policy.allowed_files):
        return PrDecision(
            kind=PrKind.REVIEW,
            branch=branch,
            title=title,
            labels=labels,
            reasons=["diff touches files outside the allowed config set"],
        )

    if config.policy.auto_merge_minors:
        return PrDecision(
            kind=PrKind.AUTO_MERGE,
            branch=branch,
            title=title,
            labels=labels,
            reasons=["config-only minor, gate green, diff within allowed files"],
        )

    return PrDecision(
        kind=PrKind.REVIEW,
        branch=branch,
        title=title,
        labels=labels,
        reasons=["auto-merge disabled for this repo"],
    )


def render_pr_body(
    *,
    plan: ChangePlan,
    gate: GateReport | None,
    decision: PrDecision,
    agent_cost_usd: float | None = None,
    agent_attempts: int = 0,
    run_url: str | None = None,
) -> str:
    """Rich, auditable PR body: changes + test results + cost."""
    lines = ["## Compatibility update", ""]
    lines += plan.summary_lines() or ["- (no changes)"]
    lines += ["", "### Policy", ""]
    lines.append(f"- Mode: **{decision.kind.value}**")
    for reason in decision.reasons:
        lines.append(f"- {reason}")
    if decision.labels:
        lines.append(f"- Labels: {', '.join(decision.labels)}")

    lines += ["", "### Gate results", ""]
    if gate is None:
        lines.append("- gate not run (dry-run)")
    else:
        for r in gate.results:
            mark = "✅" if r.ok else "❌"
            lines.append(f"- {mark} `{r.command}`")
        if gate.coverage is not None:
            floor = f" (floor {gate.coverage_floor}%)" if gate.coverage_floor is not None else ""
            lines.append(f"- Coverage: {gate.coverage:.1f}%{floor}")
        if not gate.green:
            lines += [
                "",
                "<details><summary>Failure logs (untrusted)</summary>",
                "",
                "```",
                gate.logs_tail(),
                "```",
                "",
                "</details>",
            ]

    if agent_attempts:
        lines += ["", "### Agent repair", ""]
        lines.append(f"- Attempts: {agent_attempts}")
        if agent_cost_usd is not None:
            lines.append(f"- Cost: ${agent_cost_usd:.4f}")

    lines += ["", "---", ""]
    footer = "Opened by [django-compat-bot](https://github.com/matagus/django-compat-bot)."
    if run_url:
        footer += f" [Workflow run]({run_url})."
    lines.append(footer)
    return "\n".join(lines)


def merge_commands(decision: PrDecision, pr_number: int) -> list[str]:
    """gh commands to enact the decision (executed by the workflow)."""
    if decision.kind is PrKind.AUTO_MERGE:
        return [f"gh pr merge {pr_number} --auto --squash"]
    return []
