## What & why

<!-- What does this PR change, and why? Link related issues: Fixes #123 -->

## Type of change

- [ ] Bug fix (pipeline: detect / edit / gate / repair / PR)
- [ ] New feature
- [ ] Deterministic editor change (golden fixtures updated)
- [ ] Documentation / landing page
- [ ] CI / tooling

## How was this tested?

<!-- Commands run, new/updated tests, golden-file fixture changes, dry-run audit output -->

## Checklist

- [ ] `hatch run test:cov` passes (coverage floor 90%)
- [ ] `hatch run lint:check` passes (ruff)
- [ ] Golden-file fixtures updated if editor output changed
- [ ] Docs updated (README / landing page / RUNBOOK) if behavior changed
- [ ] Safety model preserved: tests gate everything; majors and agent-touched changes keep human review