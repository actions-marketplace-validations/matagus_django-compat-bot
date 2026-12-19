"""Version helpers shared across modules (X.Y cycles only, never patches)."""

from __future__ import annotations

import re

_CYCLE_RE = re.compile(r"^\d+\.\d+$")


def is_cycle(version: str) -> bool:
    """True for ``X.Y`` cycle strings; rejects patches, rc/a/b and junk."""
    return bool(_CYCLE_RE.match(version))


def vkey(version: str) -> tuple[int, int]:
    """Sort key for an ``X.Y`` version string."""
    major, minor = version.split(".")
    return (int(major), int(minor))


def sorted_versions(versions: list[str] | set[str]) -> list[str]:
    return sorted(versions, key=vkey)


def parse_python_range(text: str) -> list[str]:
    """Parse endoflife.date ``supportedPythonVersions`` strings.

    Examples::

        "3.12 - 3.15 (added in 6.1.3)" -> ["3.12", "3.13", "3.14", "3.15"]
        "3.10 - 3.12"                  -> ["3.10", "3.11", "3.12"]
        "3.8+"                         -> [] (open-ended; caller falls back)

    Only CPython 3.x minors are produced. Open-ended or unparseable strings
    return an empty list so callers can fall back to the cached support table.
    """
    match = re.search(r"(3\.\d+)\s*-\s*(3\.\d+)", text)
    if not match:
        return []
    lo, hi = (vkey(v) for v in match.groups())
    if lo[0] != 3 or hi[0] != 3 or hi < lo:
        return []
    return [f"3.{minor}" for minor in range(lo[1], hi[1] + 1)]
