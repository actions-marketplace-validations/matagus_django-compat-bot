"""Golden-file tests for the editors: exact output pinned against real repos.

Regenerate goldens deliberately with ``UPDATE_GOLDEN=1 hatch run test:test``
after reviewing the diff — never blindly.
"""

from __future__ import annotations

import os

import pytest
import tomlkit

from compat_bot.detect import AddDjango, AddPython, ChangePlan, DropDjango, DropPython
from compat_bot.edit import (
    apply_plan,
    edit_ci,
    edit_contributing,
    edit_docs_badges,
    edit_pyproject,
    generate_ci_matrix,
    newest_combo,
    read_matrix,
    render_env_list,
)

from .conftest import FIXTURES, TODAY  # noqa: F401  (TODAY re-exported for clarity)

GOLDEN = FIXTURES / "golden"
UPDATE = os.environ.get("UPDATE_GOLDEN") == "1"


def assert_golden(name: str, actual: str) -> None:
    path = GOLDEN / name
    if UPDATE or not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(actual, encoding="utf-8")
        if not UPDATE:
            pytest.skip(f"golden {name} created; review and re-run")
    assert actual == path.read_text(encoding="utf-8"), f"golden mismatch: {name}"


def fixture(repo: str, name: str) -> str:
    return (FIXTURES / repo / name).read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# pyproject.toml
# ---------------------------------------------------------------------------


class TestReadMatrix:
    def test_generic_links(self):
        matrix = read_matrix(tomlkit.parse(fixture("generic_links", "pyproject.toml")))
        assert matrix == {
            "4.2": ["3.12"],
            "5.0": ["3.12", "3.13"],
            "5.1": ["3.12", "3.13"],
            "5.2": ["3.12", "3.13", "3.14"],
            "6.0": ["3.12", "3.13", "3.14"],
            "6.1": ["3.12", "3.13", "3.14"],
        }

    def test_planet(self):
        matrix = read_matrix(tomlkit.parse(fixture("planet", "pyproject.toml")))
        assert matrix["6.1"] == ["3.12", "3.13", "3.14", "3.15"]
        assert matrix["4.2"] == ["3.11", "3.12"]


class TestEditPyproject:
    def test_add_django_62_golden(self):
        plan = ChangePlan(adds_django=[AddDjango(version="6.2", pythons=["3.12", "3.13", "3.14", "3.15"])])
        out = edit_pyproject(fixture("generic_links", "pyproject.toml"), plan)
        assert_golden("add_django_62_pyproject.toml", out)
        doc = tomlkit.parse(out)
        matrix = read_matrix(doc)
        assert matrix["6.2"] == ["3.12", "3.13", "3.14", "3.15"]
        classifiers = [str(c) for c in doc["project"]["classifiers"]]
        assert "Framework :: Django :: 6.2" in classifiers
        assert "Programming Language :: Python :: 3.15" in classifiers
        # floors untouched on adds
        assert doc["project"]["requires-python"] == ">=3.12"
        assert str(doc["project"]["dependencies"][0]) == "Django>=4.2"

    def test_add_python_315_golden(self):
        plan = ChangePlan(adds_python=[AddPython(version="3.15", djangos=["6.1"])])
        out = edit_pyproject(fixture("generic_links", "pyproject.toml"), plan)
        assert_golden("add_python_315_pyproject.toml", out)
        matrix = read_matrix(tomlkit.parse(out))
        assert matrix["6.1"] == ["3.12", "3.13", "3.14", "3.15"]
        assert matrix["6.0"] == ["3.12", "3.13", "3.14"]  # unchanged

    def test_drop_eol_golden(self):
        from datetime import date

        plan = ChangePlan(
            drops_django=[
                DropDjango(version="4.2", eol=date(2026, 4, 7)),
                DropDjango(version="5.0", eol=date(2025, 4, 2)),
                DropDjango(version="5.1", eol=date(2025, 12, 3)),
            ],
            drops_python=[DropPython(version="3.12", eol=date(2028, 10, 31))],
        )
        # drop 3.12 too is artificial (not EOL today) but exercises floor raising
        out = edit_pyproject(fixture("generic_links", "pyproject.toml"), plan)
        assert_golden("drop_eol_pyproject.toml", out)
        doc = tomlkit.parse(out)
        matrix = read_matrix(doc)
        assert "4.2" not in matrix and "5.0" not in matrix and "5.1" not in matrix
        assert all("3.12" not in pys for pys in matrix.values())
        assert doc["project"]["requires-python"] == ">=3.13"
        assert str(doc["project"]["dependencies"][0]) == "Django>=5.2"
        classifiers = [str(c) for c in doc["project"]["classifiers"]]
        assert "Framework :: Django :: 4.2" not in classifiers
        assert "Programming Language :: Python :: 3.12" not in classifiers

    def test_idempotent_noop(self):
        text = fixture("generic_links", "pyproject.toml")
        assert edit_pyproject(text, ChangePlan()) == text

    def test_comments_preserved(self):
        text = fixture("planet", "pyproject.toml")
        plan = ChangePlan(adds_python=[AddPython(version="3.16", djangos=["6.1"])])
        out = edit_pyproject(text, plan)
        assert "# Test environment" in out


# ---------------------------------------------------------------------------
# ci.yml
# ---------------------------------------------------------------------------


class TestGenerateCiMatrix:
    def test_excludes_are_complement(self):
        matrix = {"4.2": ["3.12"], "5.2": ["3.12", "3.13"]}
        pythons, djangos, excludes = generate_ci_matrix(matrix)
        assert pythons == ["3.12", "3.13"]
        assert djangos == ["4.2", "5.2"]
        assert excludes == [{"django-version": "4.2", "python-version": "3.13"}]

    def test_full_matrix_no_excludes(self):
        matrix = {"6.1": ["3.12", "3.13"]}
        _, _, excludes = generate_ci_matrix(matrix)
        assert excludes == []


class TestEditCi:
    def test_add_django_62_golden(self):
        matrix = read_matrix(tomlkit.parse(fixture("generic_links", "pyproject.toml")))
        matrix["6.2"] = ["3.12", "3.13", "3.14", "3.15"]
        out = edit_ci(fixture("generic_links", "ci.yml"), matrix)
        assert_golden("add_django_62_ci.yml", out)
        assert '"6.2"' in out
        assert '"3.15"' in out

    def test_planet_db_jobs_follow_newest_combo(self):
        matrix = read_matrix(tomlkit.parse(fixture("planet", "pyproject.toml")))
        matrix["6.2"] = ["3.12", "3.13", "3.14", "3.15"]
        py, dj = newest_combo(matrix)
        assert (py, dj) == ("3.15", "6.2")
        out = edit_ci(fixture("planet", "ci.yml"), matrix, newest_env=f"test.py{py}-{dj}")
        assert_golden("planet_add_django_62_ci.yml", out)
        # migrations + test-databases jobs now pin the newest combo
        assert "test.py3.15-6.2:python -m django makemigrations" in out
        assert 'hatch run test.py3.15-6.2:python -m pip install "psycopg[binary]"' in out
        assert "test.py3.15-6.1" not in out
        # DB matrix itself untouched
        assert "database: [postgresql, mysql]" in out

    def test_roundtrip_stable(self):
        matrix = read_matrix(tomlkit.parse(fixture("generic_links", "pyproject.toml")))
        once = edit_ci(fixture("generic_links", "ci.yml"), matrix)
        twice = edit_ci(once, matrix)
        assert once == twice


# ---------------------------------------------------------------------------
# badges / prose / contributing
# ---------------------------------------------------------------------------


class TestDocsBadges:
    def test_readme_golden(self):
        matrix = read_matrix(tomlkit.parse(fixture("generic_links", "pyproject.toml")))
        matrix["6.2"] = ["3.12", "3.13", "3.14", "3.15"]
        out = edit_docs_badges(fixture("generic_links", "README.md"), matrix)
        assert_golden("add_django_62_README.md", out)
        assert "django-4.2%20|%205.0%20|%205.1%20|%205.2%20|%206.0%20|%206.1%20|%206.2-" in out
        assert "python-3.12%20%7C%203.13%20%7C%203.14%20%7C%203.15-blue.svg" in out
        assert "Compatible with Django 4.2 to 6.2 and Python 3.12 to 3.15." in out

    def test_index_golden(self):
        matrix = read_matrix(tomlkit.parse(fixture("generic_links", "pyproject.toml")))
        matrix["6.2"] = ["3.12", "3.13", "3.14", "3.15"]
        out = edit_docs_badges(fixture("generic_links", "index.md"), matrix)
        assert_golden("add_django_62_index.md", out)
        assert "Compatible with Django 4.2 to 6.2 and Python 3.12 to 3.15." in out

    def test_noop_when_unchanged(self):
        text = fixture("generic_links", "README.md")
        matrix = read_matrix(tomlkit.parse(fixture("generic_links", "pyproject.toml")))
        assert edit_docs_badges(text, matrix) == text


class TestContributing:
    def test_render_env_list_house_style(self):
        matrix = {
            "4.2": ["3.12"],
            "5.0": ["3.12", "3.13"],
            "5.1": ["3.12", "3.13"],
            "5.2": ["3.12", "3.13", "3.14"],
            "6.0": ["3.12", "3.13", "3.14"],
            "6.1": ["3.12", "3.13", "3.14"],
        }
        assert render_env_list(matrix) == (
            "- Python 3.12 with Django 4.2\n"
            "- Python 3.12-3.13 with Django 5.0, 5.1\n"
            "- Python 3.12-3.14 with Django 5.2, 6.0, 6.1"
        )

    def test_golden(self):
        matrix = read_matrix(tomlkit.parse(fixture("generic_links", "pyproject.toml")))
        matrix["6.2"] = ["3.12", "3.13", "3.14", "3.15"]
        out = edit_contributing(fixture("generic_links", "CONTRIBUTING.md"), matrix)
        assert_golden("add_django_62_CONTRIBUTING.md", out)
        assert "- Python 3.12-3.15 with Django 6.2" in out
        assert "View all environments: `hatch env show test`" in out

    def test_missing_section_raises(self):
        with pytest.raises(ValueError, match="Available test environments"):
            edit_contributing("# nothing here\n", {"6.1": ["3.12"]})


# ---------------------------------------------------------------------------
# orchestration
# ---------------------------------------------------------------------------


class TestApplyPlan:
    def test_full_minor_update(self):
        plan = ChangePlan(adds_django=[AddDjango(version="6.2", pythons=["3.12", "3.13", "3.14", "3.15"])])
        result = apply_plan(
            plan,
            pyproject_text=fixture("generic_links", "pyproject.toml"),
            ci_text=fixture("generic_links", "ci.yml"),
            readme_text=fixture("generic_links", "README.md"),
            index_text=fixture("generic_links", "index.md"),
            contributing_text=fixture("generic_links", "CONTRIBUTING.md"),
        )
        assert result.changed_paths == [
            ".github/workflows/ci.yml",
            "CONTRIBUTING.md",
            "README.md",
            "docs/index.md",
            "pyproject.toml",
        ]
        assert result.matrix["6.2"] == ["3.12", "3.13", "3.14", "3.15"]

    def test_empty_plan_changes_nothing(self):
        result = apply_plan(
            ChangePlan(),
            pyproject_text=fixture("generic_links", "pyproject.toml"),
            ci_text=fixture("generic_links", "ci.yml"),
            readme_text=fixture("generic_links", "README.md"),
            index_text=None,
            contributing_text=None,
        )
        assert result.files == {}
