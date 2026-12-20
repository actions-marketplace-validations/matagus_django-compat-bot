# django-compat-bot

[![PyPI version](https://img.shields.io/pypi/v/django-compat-bot)](https://pypi.org/project/django-compat-bot/)
[![Supported Python versions](https://img.shields.io/badge/python-3.12%20%7C%203.13%20%7C%203.14-blue)](https://pypi.org/project/django-compat-bot/)
[![CI](https://github.com/matagus/django-compat-bot/actions/workflows/ci.yml/badge.svg)](https://github.com/matagus/django-compat-bot/actions/workflows/ci.yml)
[![Coverage](https://codecov.io/gh/matagus/django-compat-bot/graph/badge.svg)](https://codecov.io/gh/matagus/django-compat-bot)
[![License: BSD-3-Clause](https://img.shields.io/badge/license-BSD--3--Clause-blue)](LICENSE)

Automated Django/Python version maintenance for hatch-based Django libraries.
**Hybrid pipeline:** deterministic detect + config edit with real parsers;
tests gate everything; an LLM (pi + Qwen Cloud) is invoked **only** as a
code-repair fallback when the gate goes red. Human review where it matters.

See `django-compat-bot-plan.md` (the design) and `RUNBOOK.md` (the repair
recipe fed to pi).

## Layout

```
compat_bot/            pip-installable package
  detect.py            endoflife.date + cached support table → ChangePlan (pure core)
  edit.py              tomlkit / ruamel.yaml editors + badge/prose regexes
  gate.py              test/typecheck/pre-commit runner + coverage floor
  pr.py                merge policy decision + audit PR body
  cli.py               compat-bot detect|edit|gate|pr-body (JSON on stdout)
  data/                cached Django↔Python support table
.github/workflows/
  compat-update.yml    reusable workflow (workflow_call) — the whole pipeline
templates/
  compat.yml           ~20-line caller workflow for each library
  compat.toml          per-repo config template
  compat-tag.yml       optional release hook: tag merged auto-minors (vars.AUTO_TAG_MINORS)
pi-config/models.json  Qwen Cloud provider (key via $QWEN_CLOUD_API_KEY secret)
skills/                pi skill wrapping the runbook
RUNBOOK.md             canonical 12-step recipe + repair contract
tests/                 golden-file unit tests for the editors + detect core
```

## Onboarding a repo

1. Copy `templates/compat.toml` to the repo root; set `repo`, `module`,
   `version_file`, gate commands and coverage floor.
2. Copy `templates/compat.yml` to `.github/workflows/compat.yml`.
3. Add secrets:
   - `BOT_TOKEN` — fine-grained PAT or GitHub App token with **contents:write,
     pull-requests:write, workflows:write**. The default `GITHUB_TOKEN` cannot
     push workflow-file edits, trigger CI on bot PRs, or enable auto-merge.
   - `QWEN_CLOUD_API_KEY` — for the repair fallback only.
4. Run via `workflow_dispatch` and inspect the plan/diff in the logs. Mode is
   controlled by `policy.dry_run` in `compat.toml` (pilot default `true`); the
   dispatch input can *force* a dry-run audit but never enables PRs beyond
   policy. Flip `policy.dry_run=false` for PR-only mode.
5. Phase 2+: set `policy.auto_merge_minors=true` once you trust the golden
   tests + gate on that repo.
6. Optional: copy `templates/compat-tag.yml` to `.github/workflows/` and set
   repo variable `AUTO_TAG_MINORS=true` to auto-tag merged minors → your
   existing `release.yml`/`publish.yml` chain publishes to PyPI.

## Policy (never violated)

| Situation | Outcome |
|---|---|
| Config-only minor + gate green + diff within allowed files | auto-merge (`--auto --squash`), if enabled |
| Major / EOL drop (raises floors) | ready PR, human review |
| Agent touched anything | ready PR labeled `agent-assisted`, human review |
| Still red after ≤3 repair attempts | **draft** PR + `needs-human` + logs/session artifacts |
| Dry-run (pilot default) | no PR; plan + diff printed |

## CLI

```bash
compat-bot detect --config compat.toml > plan.json     # network: endoflife.date
compat-bot edit --config compat.toml --plan plan.json [--dry-run]
compat-bot gate --config compat.toml > gate.json       # exit 1 on red
compat-bot pr-body --config compat.toml --plan plan.json --gate-report gate.json \
    --changed pyproject.toml,README.md [--agent-touched] [--dry-run]
```

## Development

```bash
hatch run test:cov     # pytest + coverage (floor 90%)
hatch run lint:check   # ruff
```

Golden-file tests pin exact editor output against real repo fixtures
(`tests/fixtures/`), which is what makes the deterministic edits trustworthy.

## Detection sources of truth

- `https://endoflife.date/api/django.json` — cycles, EOL, and
  `supportedPythonVersions` per cycle (e.g. `"3.12 - 3.15 (added in 6.1.3)"`).
- `https://endoflife.date/api/python.json` — CPython cycles/EOL.
- `compat_bot/data/django_python_support.json` — cached official Django
  support table, fallback when a range is missing/unparseable.
- **CI running each combo is the ultimate validation**: wrong Python ceilings
  fail install/tests and get excluded automatically.