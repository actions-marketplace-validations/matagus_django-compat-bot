"""CLI entry point: ``compat-bot detect|edit|gate|plan|pr-body``.

Designed to be called from the reusable workflow, one subcommand per pipeline
stage, with JSON on stdout so workflow steps can consume outputs.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

import tomlkit

from . import __version__
from .config import load_config
from .detect import HttpSource, load_support_table, plan_changes
from .edit import apply_plan, read_matrix
from .gate import bump_version, run_gate
from .pr import decide_pr, render_pr_body


def _read_optional(path: Path) -> str | None:
    return path.read_text(encoding="utf-8") if path.exists() else None


def _current_state(repo_dir: Path) -> tuple[list[str], list[str], str | None]:
    doc = tomlkit.parse((repo_dir / "pyproject.toml").read_text(encoding="utf-8"))
    matrix = read_matrix(doc)
    djangos = sorted(matrix)
    pythons = sorted({p for pys in matrix.values() for p in pys})
    requires_python = str(doc["project"].get("requires-python", ""))  # type: ignore[index]
    floor = requires_python.removeprefix(">=").strip() or None
    return djangos, pythons, floor


def _detect(args: argparse.Namespace) -> int:
    repo_dir = Path(args.repo_dir)
    load_config(repo_dir / args.config)  # validate config early
    djangos, pythons, floor = _current_state(repo_dir)
    source = HttpSource()
    plan = plan_changes(
        current_django=djangos,
        current_python=pythons,
        django_cycles=source.django_cycles(),
        python_cycles=source.python_cycles(),
        support_table=load_support_table(),
        today=date.today(),
        repo_python_floor=floor,
    )
    print(
        json.dumps(
            {
                "empty": plan.empty,
                "breaking": plan.breaking,
                "branch": plan.branch_name(),
                "title": plan.title(),
                "summary": plan.summary_lines(),
                "adds_django": [{"version": a.version, "pythons": a.pythons} for a in plan.adds_django],
                "adds_python": [{"version": a.version, "djangos": a.djangos} for a in plan.adds_python],
                "drops_django": [{"version": d.version, "eol": d.eol.isoformat()} for d in plan.drops_django],
                "drops_python": [{"version": d.version, "eol": d.eol.isoformat()} for d in plan.drops_python],
            },
            indent=2,
        )
    )
    return 0


def _plan_from_json(path: Path):
    from .detect import AddDjango, AddPython, ChangePlan, DropDjango, DropPython

    raw = json.loads(path.read_text(encoding="utf-8"))
    return ChangePlan(
        adds_django=[AddDjango(version=a["version"], pythons=a["pythons"]) for a in raw.get("adds_django", [])],
        adds_python=[AddPython(version=a["version"], djangos=a["djangos"]) for a in raw.get("adds_python", [])],
        drops_django=[
            DropDjango(version=d["version"], eol=date.fromisoformat(d["eol"])) for d in raw.get("drops_django", [])
        ],
        drops_python=[
            DropPython(version=d["version"], eol=date.fromisoformat(d["eol"])) for d in raw.get("drops_python", [])
        ],
    )


def _edit(args: argparse.Namespace) -> int:
    repo_dir = Path(args.repo_dir)
    config = load_config(repo_dir / args.config)
    plan = _plan_from_json(Path(args.plan))
    if plan.empty:
        print(json.dumps({"changed": []}))
        return 0

    result = apply_plan(
        plan,
        pyproject_text=(repo_dir / "pyproject.toml").read_text(encoding="utf-8"),
        ci_text=(repo_dir / config.ci_workflow).read_text(encoding="utf-8"),
        readme_text=(repo_dir / config.docs.readme).read_text(encoding="utf-8"),
        index_text=_read_optional(repo_dir / config.docs.index),
        contributing_text=_read_optional(repo_dir / config.docs.contributing),
    )
    if not args.dry_run:
        for rel, text in result.files.items():
            target = repo_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        kind = "major" if plan.breaking else "minor"
        bump = bump_version(repo_dir, kind)
        if not bump.ok:
            print(bump.output, file=sys.stderr)
            return 1
    print(json.dumps({"changed": result.changed_paths, "dry_run": args.dry_run}, indent=2))
    return 0


def _gate(args: argparse.Namespace) -> int:
    repo_dir = Path(args.repo_dir)
    config = load_config(repo_dir / args.config)
    report = run_gate(config, repo_dir)
    print(
        json.dumps(
            {
                "green": report.green,
                "failed": report.failed_commands,
                "coverage": report.coverage,
                "logs_tail": report.logs_tail(),
            },
            indent=2,
        )
    )
    return 0 if report.green else 1


def _pr_body(args: argparse.Namespace) -> int:
    repo_dir = Path(args.repo_dir)
    config = load_config(repo_dir / args.config)
    plan = _plan_from_json(Path(args.plan))
    gate = None
    if args.gate_report:
        from .gate import CommandResult, GateReport, gate_commands

        raw = json.loads(Path(args.gate_report).read_text(encoding="utf-8"))
        failed = set(raw.get("failed", []))
        # `compat-bot gate` emits green/failed/logs_tail; reconstruct per-command
        # results from the configured command list (fail-fast: everything after
        # the first failure did not run).
        cmds = gate_commands(config)
        results = []
        hit_failure = False
        for cmd in cmds:
            if hit_failure:
                break
            if cmd in failed:
                results.append(CommandResult(command=cmd, exit_code=1, output=raw.get("logs_tail", "")))
                hit_failure = True
            else:
                results.append(CommandResult(command=cmd, exit_code=0, output=""))
        if not results and raw.get("green"):
            # No per-command detail available; synthesize a single green result.
            results = [CommandResult(command="gate", exit_code=0, output="")]
        gate = GateReport(
            results=results,
            coverage=raw.get("coverage"),
            coverage_floor=config.gate.coverage_floor,
        )
    decision = decide_pr(
        config=config,
        plan=plan,
        gate=gate,
        changed_paths=args.changed.split(",") if args.changed else [],
        agent_touched=args.agent_touched,
        dry_run=args.dry_run,
    )
    body = render_pr_body(
        plan=plan,
        gate=gate,
        decision=decision,
        agent_cost_usd=args.agent_cost,
        agent_attempts=args.agent_attempts,
        run_url=args.run_url,
    )
    print(
        json.dumps(
            {
                "kind": decision.kind.value,
                "branch": decision.branch,
                "title": decision.title,
                "labels": decision.labels,
                "draft": decision.draft,
                "should_open_pr": decision.should_open_pr,
                "body": body,
            },
            indent=2,
        )
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="compat-bot", description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_detect = sub.add_parser("detect", help="fetch release/EOL data and emit a change plan (JSON)")
    p_detect.add_argument("--repo-dir", default=".")
    p_detect.add_argument("--config", default="compat.toml")
    p_detect.set_defaults(func=_detect)

    p_edit = sub.add_parser("edit", help="apply a plan with real parsers; bump version via hatch")
    p_edit.add_argument("--repo-dir", default=".")
    p_edit.add_argument("--config", default="compat.toml")
    p_edit.add_argument("--plan", required=True, help="path to detect JSON output")
    p_edit.add_argument("--dry-run", action="store_true", help="compute changes without writing")
    p_edit.set_defaults(func=_edit)

    p_gate = sub.add_parser("gate", help="run tests/typecheck/pre-commit; exit 1 on red")
    p_gate.add_argument("--repo-dir", default=".")
    p_gate.add_argument("--config", default="compat.toml")
    p_gate.set_defaults(func=_gate)

    p_pr = sub.add_parser("pr-body", help="decide PR kind and render the audit body (JSON)")
    p_pr.add_argument("--repo-dir", default=".")
    p_pr.add_argument("--config", default="compat.toml")
    p_pr.add_argument("--plan", required=True)
    p_pr.add_argument("--gate-report", default=None, help="path to gate JSON output")
    p_pr.add_argument("--changed", default="", help="comma-separated changed paths")
    p_pr.add_argument("--agent-touched", action="store_true")
    p_pr.add_argument("--agent-attempts", type=int, default=0)
    p_pr.add_argument("--agent-cost", type=float, default=None)
    p_pr.add_argument("--dry-run", action="store_true", default=None)
    p_pr.add_argument("--run-url", default=None)
    p_pr.set_defaults(func=_pr_body)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
