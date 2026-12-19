"""Shared fixtures: real repo snapshots + frozen endoflife.date payloads."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from compat_bot.detect import Cycle, load_support_table

FIXTURES = Path(__file__).parent / "fixtures"
TODAY = date(2026, 12, 19)


@pytest.fixture
def fixtures_dir() -> Path:
    return FIXTURES


@pytest.fixture
def support_table() -> dict[str, list[str]]:
    return load_support_table()


def _cycles(raw: list[dict]) -> list[Cycle]:
    return [Cycle.from_api(r) for r in raw]


@pytest.fixture
def django_cycles() -> list[Cycle]:
    """Frozen snapshot of endoflife.date/api/django.json (2026-12-19)."""
    return _cycles(json.loads((FIXTURES / "django_cycles.json").read_text()))


@pytest.fixture
def python_cycles() -> list[Cycle]:
    """Frozen snapshot of endoflife.date/api/python.json (2026-12-19)."""
    return _cycles(json.loads((FIXTURES / "python_cycles.json").read_text()))
