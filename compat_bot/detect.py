"""Detect: what to add and what to drop. No AI, no network in the decision core.

Sources of truth (fetched by :class:`HttpSource`, cached as JSON fixtures in
tests):

- ``https://endoflife.date/api/django.json`` — cycles, EOL dates and the
  ``supportedPythonVersions`` range per cycle.
- ``https://endoflife.date/api/python.json`` — CPython cycles and EOL dates.
- ``data/django_python_support.json`` — cached copy of Django's official
  "What Python version can I use?" table; fallback when endoflife.date has no
  parseable range for a cycle. CI running the combo is the ultimate validation.

The decision core (:func:`plan_changes`) is pure so it can be golden-tested.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import httpx

from .versions import is_cycle, parse_python_range, sorted_versions, vkey

DATA_DIR = Path(__file__).parent / "data"

ENDOFLIFE_DJANGO_URL = "https://endoflife.date/api/django.json"
ENDOFLIFE_PYTHON_URL = "https://endoflife.date/api/python.json"


@dataclass(frozen=True)
class Cycle:
    """One X.Y release cycle from endoflife.date."""

    cycle: str
    release_date: date | None
    eol: date | None
    latest: str
    lts: bool = False
    supported_python: list[str] = field(default_factory=list)

    @classmethod
    def from_api(cls, raw: dict) -> Cycle:
        return cls(
            cycle=str(raw["cycle"]),
            release_date=_parse_date(raw.get("releaseDate")),
            eol=_parse_date(raw.get("eol")),
            latest=str(raw.get("latest", "")),
            lts=bool(raw.get("lts", False)),
            supported_python=parse_python_range(str(raw.get("supportedPythonVersions", ""))),
        )

    def released(self, today: date) -> bool:
        return self.release_date is not None and self.release_date <= today

    def is_eol(self, today: date) -> bool:
        return self.eol is not None and self.eol < today


def _parse_date(value: object) -> date | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


class HttpSource:
    """Fetches live cycle data. Kept apart from the pure decision core."""

    def __init__(self, client: httpx.Client | None = None) -> None:
        self._client = client or httpx.Client(timeout=30.0, follow_redirects=True)

    def django_cycles(self) -> list[Cycle]:
        resp = self._client.get(ENDOFLIFE_DJANGO_URL)
        resp.raise_for_status()
        return [Cycle.from_api(raw) for raw in resp.json() if is_cycle(str(raw.get("cycle", "")))]

    def python_cycles(self) -> list[Cycle]:
        resp = self._client.get(ENDOFLIFE_PYTHON_URL)
        resp.raise_for_status()
        return [Cycle.from_api(raw) for raw in resp.json() if is_cycle(str(raw.get("cycle", "")))]


def load_support_table(path: Path | None = None) -> dict[str, list[str]]:
    """Cached Django→Python support table (fallback for missing ranges)."""
    raw = json.loads((path or DATA_DIR / "django_python_support.json").read_text(encoding="utf-8"))
    return {k: list(v) for k, v in raw["django"].items()}


def pythons_for_django(cycle: Cycle, support_table: dict[str, list[str]]) -> list[str]:
    """Authoritative-ish Python set for a Django cycle.

    Prefers endoflife.date's ``supportedPythonVersions`` range; falls back to
    the cached official table. Wrong combos are caught by CI, which fails the
    install/tests and gets them excluded — this self-corrects the ceiling.
    """
    if cycle.supported_python:
        return sorted_versions(cycle.supported_python)
    return sorted_versions(support_table.get(cycle.cycle, []))


@dataclass(frozen=True)
class AddDjango:
    version: str
    pythons: list[str]


@dataclass(frozen=True)
class DropDjango:
    version: str
    eol: date


@dataclass(frozen=True)
class AddPython:
    version: str
    djangos: list[str]


@dataclass(frozen=True)
class DropPython:
    version: str
    eol: date


Action = AddDjango | DropDjango | AddPython | DropPython


@dataclass
class ChangePlan:
    adds_django: list[AddDjango] = field(default_factory=list)
    drops_django: list[DropDjango] = field(default_factory=list)
    adds_python: list[AddPython] = field(default_factory=list)
    drops_python: list[DropPython] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not (self.adds_django or self.drops_django or self.adds_python or self.drops_python)

    @property
    def breaking(self) -> bool:
        """EOL drops raise floors → review PR, never auto-merge."""
        return bool(self.drops_django or self.drops_python)

    @property
    def config_only_minor(self) -> bool:
        return not self.breaking and not self.empty

    def branch_name(self) -> str:
        parts = [f"django-{a.version}" for a in self.adds_django]
        parts += [f"python-{a.version}" for a in self.adds_python]
        parts += [f"drop-django-{d.version}" for d in self.drops_django]
        parts += [f"drop-python-{d.version}" for d in self.drops_python]
        return "auto/" + "-".join(parts) if parts else "auto/compat"

    def title(self) -> str:
        bits = []
        if self.adds_django:
            bits.append("add Django " + ", ".join(a.version for a in self.adds_django))
        if self.adds_python:
            bits.append("add Python " + ", ".join(a.version for a in self.adds_python))
        if self.drops_django:
            bits.append("drop EOL Django " + ", ".join(d.version for d in self.drops_django))
        if self.drops_python:
            bits.append("drop EOL Python " + ", ".join(d.version for d in self.drops_python))
        return "compat: " + "; ".join(bits) if bits else "compat: no changes"

    def summary_lines(self) -> list[str]:
        lines = []
        for a in self.adds_django:
            lines.append(f"- Add Django {a.version} (Python {', '.join(a.pythons)})")
        for a in self.adds_python:
            lines.append(f"- Add Python {a.version} (Django {', '.join(a.djangos)})")
        for d in self.drops_django:
            lines.append(f"- Drop Django {d.version} (EOL {d.eol.isoformat()})")
        for d in self.drops_python:
            lines.append(f"- Drop Python {d.version} (EOL {d.eol.isoformat()})")
        return lines


def plan_changes(
    *,
    current_django: list[str],
    current_python: list[str],
    django_cycles: list[Cycle],
    python_cycles: list[Cycle],
    support_table: dict[str, list[str]],
    today: date,
    repo_python_floor: str | None = None,
) -> ChangePlan:
    """Pure decision core: compare repo state against release/EOL data.

    - Add a Django cycle only when it is released (``releaseDate <= today``)
      and not already supported. Patch/rc/a/b never appear: cycles are X.Y.
    - Add a Python cycle only when released, not EOL, and at least one
      supported Django cycle supports it.
    - Drop cycles whose ``eol`` date has passed. ``repo_python_floor`` (from
      ``requires-python``) protects Pythons the repo still claims even if a
      cycle looks EOL — dropping below the declared floor is a human decision.
    """
    plan = ChangePlan()
    cur_dj = set(current_django)
    cur_py = set(current_python)

    dj_by_cycle = {c.cycle: c for c in django_cycles}
    py_by_cycle = {c.cycle: c for c in python_cycles}

    # --- Django adds ---
    for cyc in sorted(django_cycles, key=lambda c: vkey(c.cycle)):
        if cyc.cycle in cur_dj or not cyc.released(today) or cyc.is_eol(today):
            continue
        pythons = pythons_for_django(cyc, support_table)
        if not pythons:
            continue
        # Intersect with Pythons the repo could actually run: released, not EOL.
        usable = [
            p
            for p in pythons
            if p in py_by_cycle and py_by_cycle[p].released(today) and not py_by_cycle[p].is_eol(today)
        ]
        if not usable:
            continue
        plan.adds_django.append(AddDjango(version=cyc.cycle, pythons=usable))

    # --- Django drops ---
    for ver in sorted_versions(cur_dj):
        cyc = dj_by_cycle.get(ver)
        if cyc is not None and cyc.is_eol(today):
            assert cyc.eol is not None
            plan.drops_django.append(DropDjango(version=ver, eol=cyc.eol))

    # --- Python adds ---
    surviving_dj = (cur_dj | {a.version for a in plan.adds_django}) - {d.version for d in plan.drops_django}
    # Pythons already scheduled to arrive via a Django add are not separate adds.
    covered_py = cur_py | {p for a in plan.adds_django for p in a.pythons}
    # Only extend Pythons the repo already claims: adopting an older Python
    # (below requires-python) just because some Django supports it would widen
    # support, which is a human decision, not maintenance.
    min_cur_py = min((vkey(p) for p in cur_py), default=None)
    for cyc in sorted(python_cycles, key=lambda c: vkey(c.cycle)):
        if cyc.cycle in covered_py or not cyc.released(today) or cyc.is_eol(today):
            continue
        if min_cur_py is not None and vkey(cyc.cycle) < min_cur_py:
            continue
        djangos = [
            dj
            for dj in sorted_versions(surviving_dj)
            if cyc.cycle in pythons_for_django(dj_by_cycle[dj], support_table)
        ]
        if djangos:
            plan.adds_python.append(AddPython(version=cyc.cycle, djangos=djangos))

    # --- Python drops ---
    for ver in sorted_versions(cur_py):
        cyc = py_by_cycle.get(ver)
        if cyc is None or not cyc.is_eol(today):
            continue
        if repo_python_floor is not None and vkey(ver) < vkey(repo_python_floor):
            # Below the declared requires-python floor: not ours to drop.
            continue
        assert cyc.eol is not None
        plan.drops_python.append(DropPython(version=ver, eol=cyc.eol))

    return plan
