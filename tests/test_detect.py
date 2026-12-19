"""Golden-file tests for the detect decision core (pure, frozen API data)."""

from __future__ import annotations

from datetime import date

from compat_bot.detect import Cycle, load_support_table, plan_changes, pythons_for_django
from compat_bot.versions import is_cycle, parse_python_range, vkey

from .conftest import TODAY


def _plan(django_cycles, python_cycles, support_table, *, djangos, pythons, today=TODAY, floor=None):
    return plan_changes(
        current_django=djangos,
        current_python=pythons,
        django_cycles=django_cycles,
        python_cycles=python_cycles,
        support_table=support_table,
        today=today,
        repo_python_floor=floor,
    )


class TestVersions:
    def test_is_cycle(self):
        assert is_cycle("6.1")
        assert is_cycle("3.14")
        assert not is_cycle("6.1.4")
        assert not is_cycle("6.2rc1")
        assert not is_cycle("6.2a1")
        assert not is_cycle("6.2b2")
        assert not is_cycle("6")
        assert not is_cycle("")

    def test_vkey_orders_numerically(self):
        assert vkey("6.10") > vkey("6.9")
        assert vkey("5.2") < vkey("6.0")

    def test_parse_python_range(self):
        assert parse_python_range("3.12 - 3.15 (added in 6.1.3)") == ["3.12", "3.13", "3.14", "3.15"]
        assert parse_python_range("3.10 - 3.12") == ["3.10", "3.11", "3.12"]
        assert parse_python_range("3.8+") == []
        assert parse_python_range("") == []
        assert parse_python_range("garbage") == []


class TestSupportTable:
    def test_prefers_endoflife_range(self, support_table):
        cyc = Cycle.from_api(
            {
                "cycle": "6.1",
                "releaseDate": "2026-08-05",
                "eol": "2027-12-31",
                "latest": "6.1.4",
                "supportedPythonVersions": "3.12 - 3.15 (added in 6.1.3)",
            }
        )
        assert pythons_for_django(cyc, support_table) == ["3.12", "3.13", "3.14", "3.15"]

    def test_falls_back_to_cached_table(self, support_table):
        cyc = Cycle.from_api({"cycle": "5.2", "releaseDate": "2025-04-02", "eol": "2028-04-30", "latest": "5.2.20"})
        assert pythons_for_django(cyc, support_table) == ["3.10", "3.11", "3.12", "3.13", "3.14"]

    def test_unknown_cycle_empty(self, support_table):
        cyc = Cycle.from_api({"cycle": "9.9", "releaseDate": "2030-01-01", "eol": "2031-01-01", "latest": "9.9.0"})
        assert pythons_for_django(cyc, support_table) == []

    def test_shipped_table_loads(self):
        table = load_support_table()
        assert table["6.1"] == ["3.12", "3.13", "3.14", "3.15"]


class TestPlanAdds:
    def test_generic_links_up_to_date_is_empty(self, django_cycles, python_cycles, support_table):
        plan = _plan(
            django_cycles,
            python_cycles,
            support_table,
            djangos=["4.2", "5.0", "5.1", "5.2", "6.0", "6.1"],
            pythons=["3.12", "3.13", "3.14"],
        )
        # 4.2/5.0/5.1 are EOL by TODAY → drops; no released unsupprted Django
        # cycle exists yet, and 3.15 only pairs with 6.1 which is present.
        assert plan.adds_django == []
        assert [d.version for d in plan.drops_django] == ["4.2", "5.0", "5.1"]
        assert plan.breaking

    def test_adds_new_django_cycle(self, django_cycles, python_cycles, support_table):
        future = Cycle.from_api(
            {
                "cycle": "6.2",
                "releaseDate": "2026-12-02",
                "eol": "2028-04-30",
                "latest": "6.2.0",
                "supportedPythonVersions": "3.12 - 3.15",
            }
        )
        plan = _plan(
            [*django_cycles, future],
            python_cycles,
            support_table,
            djangos=["5.2", "6.0", "6.1"],
            pythons=["3.12", "3.13", "3.14", "3.15"],
        )
        assert [(a.version, a.pythons) for a in plan.adds_django] == [("6.2", ["3.12", "3.13", "3.14", "3.15"])]
        assert plan.config_only_minor
        assert plan.branch_name() == "auto/django-6.2"
        assert plan.title() == "compat: add Django 6.2"

    def test_unreleased_cycle_not_added(self, django_cycles, python_cycles, support_table):
        future = Cycle.from_api(
            {
                "cycle": "6.2",
                "releaseDate": "2027-04-01",
                "eol": "2028-08-30",
                "latest": "6.2rc1",
                "supportedPythonVersions": "3.12 - 3.15",
            }
        )
        plan = _plan(
            [*django_cycles, future],
            python_cycles,
            support_table,
            djangos=["5.2", "6.0", "6.1"],
            pythons=["3.12", "3.13", "3.14", "3.15"],
        )
        assert plan.adds_django == []

    def test_adds_python_when_a_supported_django_allows_it(self, django_cycles, python_cycles, support_table):
        plan = _plan(
            django_cycles,
            python_cycles,
            support_table,
            djangos=["5.2", "6.0", "6.1"],
            pythons=["3.12", "3.13", "3.14"],
        )
        assert [(a.version, a.djangos) for a in plan.adds_python] == [("3.15", ["6.1"])]
        assert plan.config_only_minor

    def test_python_not_added_without_django_support(self, django_cycles, python_cycles, support_table):
        plan = _plan(
            django_cycles,
            python_cycles,
            support_table,
            djangos=["5.2", "6.0"],
            pythons=["3.12", "3.13", "3.14"],
        )
        assert plan.adds_python == []

    def test_eol_python_never_added(self, django_cycles, python_cycles, support_table):
        plan = _plan(
            django_cycles,
            python_cycles,
            support_table,
            djangos=["4.2", "5.2"],
            pythons=["3.11", "3.12"],
        )
        assert all(a.version != "3.10" for a in plan.adds_python)  # 3.10 EOL 2026-10-01


class TestPlanDrops:
    def test_drops_eol_django(self, django_cycles, python_cycles, support_table):
        plan = _plan(
            django_cycles,
            python_cycles,
            support_table,
            djangos=["4.2", "5.0", "5.1", "5.2"],
            pythons=["3.12"],
        )
        assert [(d.version, d.eol) for d in plan.drops_django] == [
            ("4.2", date(2026, 4, 7)),
            ("5.0", date(2025, 4, 2)),
            ("5.1", date(2025, 12, 3)),
        ]
        assert plan.breaking
        assert not plan.config_only_minor

    def test_drops_eol_python_at_floor(self, django_cycles, python_cycles, support_table):
        plan = _plan(
            django_cycles,
            python_cycles,
            support_table,
            djangos=["5.2", "6.0"],
            pythons=["3.10", "3.11", "3.12"],
            floor="3.10",
        )
        assert [d.version for d in plan.drops_python] == ["3.10"]

    def test_python_below_declared_floor_not_dropped(self, django_cycles, python_cycles, support_table):
        plan = _plan(
            django_cycles,
            python_cycles,
            support_table,
            djangos=["5.2"],
            pythons=["3.10", "3.12"],
            floor="3.12",
        )
        assert plan.drops_python == []

    def test_no_drop_before_eol_date(self, django_cycles, python_cycles, support_table):
        plan = _plan(
            django_cycles,
            python_cycles,
            support_table,
            djangos=["5.2", "6.0"],
            pythons=["3.12"],
            today=date(2026, 1, 1),
        )
        assert plan.drops_django == []
        assert plan.drops_python == []


class TestPlanSummary:
    def test_branch_and_title_combined(self, django_cycles, python_cycles, support_table):
        future = Cycle.from_api(
            {
                "cycle": "6.2",
                "releaseDate": "2026-12-02",
                "eol": "2028-04-30",
                "latest": "6.2.0",
                "supportedPythonVersions": "3.12 - 3.15",
            }
        )
        plan = _plan(
            [*django_cycles, future],
            python_cycles,
            support_table,
            djangos=["4.2", "5.2", "6.0", "6.1"],
            pythons=["3.12", "3.13", "3.14"],
        )
        assert plan.branch_name() == "auto/django-6.2-drop-django-4.2"
        assert "add Django 6.2" in plan.title()
        assert "drop EOL Django 4.2" in plan.title()
        assert plan.summary_lines()
