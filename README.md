# django-compat-bot

[![GitHub Marketplace](https://img.shields.io/badge/GitHub%20Marketplace-Django%20Compat%20Bot-2ea44f?logo=githubactions&logoColor=white)](https://github.com/marketplace/actions/django-compat-bot)
[![Supported Python versions](https://img.shields.io/badge/python-3.12%20%7C%203.13%20%7C%203.14%20%7C%203.15-blue)](https://github.com/matagus/django-compat-bot/blob/main/pyproject.toml)
[![CI](https://github.com/matagus/django-compat-bot/actions/workflows/ci.yml/badge.svg)](https://github.com/matagus/django-compat-bot/actions/workflows/ci.yml)
[![Coverage](https://codecov.io/gh/matagus/django-compat-bot/graph/badge.svg)](https://codecov.io/gh/matagus/django-compat-bot)
[![License: BSD-3-Clause](https://img.shields.io/badge/license-BSD--3--Clause-blue)](LICENSE)

**Automated Django & Python version compatibility maintenance for your libraries — a GitHub Action with AI-assisted code repair.**

📖 **[Landing page & documentation](https://matagus.github.io/django-compat-bot/)** · [GitHub Marketplace](https://github.com/marketplace/actions/django-compat-bot) · [Issues](https://github.com/matagus/django-compat-bot/issues)

## What problem does this solve?

Every new Django or Python release forces maintainers through the same chore: bump
classifiers, extend CI matrices, raise version floors, fix what breaks — for *every
library you maintain*. It is tedious, easy to forget, and stale compatibility metadata
quietly costs you users and contributors.

django-compat-bot automates it with a **hybrid pipeline**:

- **Deterministic detect + config edit** with real parsers (`tomlkit`, `ruamel.yaml`) — no AI, no `sed`.
- **Tests gate everything**: your test suite, typecheck and coverage floor decide what is safe.
- **AI code repair only on red**: the [pi coding agent](https://pi.dev) (Qwen Cloud) gets a bounded,
  allowlisted attempt to fix code *only* when the gate fails.
- **Human review where it matters**: majors, EOL drops and agent-touched changes always get a human.

## Quick start

Onboard a hatch-based Django library in three commands:

```bash
curl -fsSL https://raw.githubusercontent.com/matagus/django-compat-bot/main/templates/compat.yml -o .github/workflows/compat.yml && curl -fsSL https://raw.githubusercontent.com/matagus/django-compat-bot/main/templates/compat.toml -o compat.toml  # 1. copy workflow + config
gh secret set BOT_TOKEN && gh secret set QWEN_CLOUD_API_KEY  # 2. add secrets (paste values when prompted)
gh workflow run compat.yml                                   # 3. run a dry-run audit
```

Then edit `compat.toml` (`repo`, `module`, `version_file`, gate commands) and inspect the
plan/diff in the Actions logs. Dry-run is the default pilot policy; flip
`policy.dry_run = false` when you are ready for real PRs. Full walkthrough on the
[landing page](https://matagus.github.io/django-compat-bot/#quick-start).

### Use it as a GitHub Action

Listed on the [GitHub Marketplace](https://github.com/marketplace/actions/django-compat-bot).
Instead of the reusable workflow, you can use the action directly in any job:

```yaml
- uses: matagus/django-compat-bot@v1
  with:
    github_token: ${{ secrets.BOT_TOKEN }}
    qwen_cloud_api_key: ${{ secrets.QWEN_CLOUD_API_KEY }}  # repair fallback only
    # config: compat.toml   # dry_run: false   # enable_repair: true
```

Outputs: `empty`, `changed`, `dry-run`, `kind`, `branch`, `pr-number`, `pr-url`.

## How it works

```
detect → edit config → gate (tests) → [repair only if red] → policy PR
```

1. **Detect** — support windows from `endoflife.date` + a cached official Django↔Python
   table produce a `ChangePlan` (pure, no side effects).
2. **Edit** — parsers update `pyproject.toml`, CI matrices, README badges/prose and docs.
3. **Gate** — your configured test/typecheck/pre-commit commands plus a coverage floor.
4. **Repair** — only on a red gate: pi attempts a minimal code fix (≤ `max_repair_attempts`,
   default 3), re-running the gate after each attempt. Failure logs are treated as
   **untrusted input**; the tool allowlist is enforced.
5. **PR** — merge policy decides between auto-merge, ready PR, or draft PR + `needs-human`.

The canonical repair recipe fed to pi lives in [`RUNBOOK.md`](RUNBOOK.md).

## Merge policy (never violated)

| Situation | Outcome |
|---|---|
| Config-only minor + gate green + diff within allowed files | auto-merge (`--auto --squash`), if enabled |
| Major / EOL drop (raises floors) | ready PR, human review |
| Agent touched anything | ready PR labeled `agent-assisted`, human review |
| Still red after ≤3 repair attempts | **draft** PR + `needs-human` + logs/session artifacts |
| Dry-run (pilot default) | no PR; plan + diff printed |

## Onboarding a repo (detailed)

1. Copy [`templates/compat.toml`](templates/compat.toml) to the repo root; set `repo`,
   `module`, `version_file`, gate commands and coverage floor.
2. Copy [`templates/compat.yml`](templates/compat.yml) to `.github/workflows/compat.yml`.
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
6. Optional: copy [`templates/compat-tag.yml`](templates/compat-tag.yml) to
   `.github/workflows/` and set repo variable `AUTO_TAG_MINORS=true` to auto-tag
   merged minors → your existing `release.yml`/`publish.yml` chain publishes to PyPI.

## CLI

The pipeline is also a plain Python package, installable from git
(`pip install git+https://github.com/matagus/django-compat-bot.git`):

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
CI runs the suite on Python 3.12, 3.13, 3.14 and 3.15.

## Detection sources of truth

- `https://endoflife.date/api/django.json` — cycles, EOL, and
  `supportedPythonVersions` per cycle (e.g. `"3.12 - 3.15 (added in 6.1.3)"`).
- `https://endoflife.date/api/python.json` — CPython cycles/EOL.
- `compat_bot/data/django_python_support.json` — cached official Django
  support table, fallback when a range is missing/unparseable.
- **CI running each combo is the ultimate validation**: wrong Python ceilings
  fail install/tests and get excluded automatically.

## Repository layout

```
compat_bot/            pip-installable package
  detect.py            endoflife.date + cached support table → ChangePlan (pure core)
  edit.py              tomlkit / ruamel.yaml editors + badge/prose regexes
  gate.py              test/typecheck/pre-commit runner + coverage floor
  pr.py                merge policy decision + audit PR body
  cli.py               compat-bot detect|edit|gate|pr-body (JSON on stdout)
  data/                cached Django↔Python support table
action.yml             composite GitHub Action (Marketplace entry point)
.github/workflows/
  compat-update.yml    reusable workflow (workflow_call) — the whole pipeline
  ci.yml               this repo's CI (lint + test matrix + coverage)
  pages.yml            builds & deploys the landing page from docs/
docs/                  landing page (GitHub Pages) + social card assets
templates/
  compat.yml           ~20-line caller workflow for each library
  compat.toml          per-repo config template
  compat-tag.yml       optional release hook: tag merged auto-minors (vars.AUTO_TAG_MINORS)
pi-config/models.json  Qwen Cloud provider (key via $QWEN_CLOUD_API_KEY secret)
skills/                pi skill wrapping the runbook
RUNBOOK.md             canonical 12-step recipe + repair contract
tests/                 golden-file unit tests for the editors + detect core
```

## License

[BSD-3-Clause](LICENSE) © 2026 Matias Agustin Mendez