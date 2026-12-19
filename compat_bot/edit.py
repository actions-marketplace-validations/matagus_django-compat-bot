"""Edit: mutate config with real parsers, never ``sed`` on structure.

- ``pyproject.toml`` via **tomlkit** (round-trip: comments/order preserved).
- ``ci.yml`` via **ruamel.yaml** round-trip; the CI matrix is *generated from*
  the hatch matrix so the two cannot drift.
- README / docs/index.md badges + prose via stable, narrow regexes (these are
  prose, not structure).
- CONTRIBUTING.md test-env list regenerated from the matrix.
- Version bumps go through ``hatch version`` (see :mod:`compat_bot.gate`),
  never regex.

Every editor returns the new text and is a pure function of its inputs so the
golden-file tests can pin exact output.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass

import tomlkit
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq
from ruamel.yaml.scalarstring import DoubleQuotedScalarString as DQ

from .detect import ChangePlan
from .versions import sorted_versions, vkey

# ---------------------------------------------------------------------------
# pyproject.toml (tomlkit)
# ---------------------------------------------------------------------------


def read_matrix(doc: tomlkit.TOMLDocument) -> dict[str, list[str]]:
    """Current hatch test matrix as ``{django_version: [pythons]}``."""
    matrices = doc["tool"]["hatch"]["envs"]["test"]["matrix"]  # type: ignore[index]
    out: dict[str, list[str]] = {}
    for entry in matrices:
        for dj in entry["django"]:
            out.setdefault(str(dj), [])
            for py in entry["python"]:
                if str(py) not in out[str(dj)]:
                    out[str(dj)].append(str(py))
    return {dj: sorted_versions(pys) for dj, pys in out.items()}


def _dq_array(values: list[str]) -> tomlkit.items.Array:
    arr = tomlkit.array()
    arr.multiline(False)
    for v in values:
        arr.append(tomlkit.string(v, literal=False))
    return arr


def _sorted_classifier_insert(classifiers: tomlkit.items.Array, value: str) -> None:
    """Insert a classifier keeping the existing alphabetical grouping."""
    if value in [str(c) for c in classifiers]:
        return
    idx = len(classifiers)
    for i, existing in enumerate(classifiers):
        if str(existing) > value:
            idx = i
            break
    classifiers.insert(idx, value)


def edit_pyproject(text: str, plan: ChangePlan) -> str:
    """Apply adds/drops to classifiers, hatch matrix and dependency floors."""
    if plan.empty:
        return text
    doc = tomlkit.parse(text)
    matrix = read_matrix(doc)

    for add in plan.adds_django:
        matrix[add.version] = sorted_versions(set(matrix.get(add.version, [])) | set(add.pythons))
    for add in plan.adds_python:
        for dj in add.djangos:
            if dj in matrix:
                matrix[dj] = sorted_versions(set(matrix[dj]) | {add.version})
    for drop in plan.drops_django:
        matrix.pop(drop.version, None)
    for drop in plan.drops_python:
        for dj, pys in matrix.items():
            matrix[dj] = [p for p in pys if p != drop.version]
        matrix = {dj: pys for dj, pys in matrix.items() if pys}

    # --- classifiers (mutate in place to preserve formatting/comments) ---
    project = doc["project"]
    classifiers = project["classifiers"]  # type: ignore[index]
    for ver in matrix:
        _sorted_classifier_insert(classifiers, f"Framework :: Django :: {ver}")
    all_py = sorted_versions({p for pys in matrix.values() for p in pys})
    for py in all_py:
        _sorted_classifier_insert(classifiers, f"Programming Language :: Python :: {py}")
    dropped_dj = {d.version for d in plan.drops_django}
    dropped_py = {d.version for d in plan.drops_python}
    for c in list(classifiers):
        s = str(c)
        if (s.startswith("Framework :: Django :: ") and s.rsplit(":: ", 1)[1] in dropped_dj) or (
            s.startswith("Programming Language :: Python :: ") and s.rsplit(":: ", 1)[1] in dropped_py
        ):
            classifiers.remove(s)

    # --- hatch matrix tables (mutate existing entries; append/remove as needed) ---
    envs_test = doc["tool"]["hatch"]["envs"]["test"]  # type: ignore[index]
    matrices = envs_test["matrix"]
    existing = {str(entry["django"][0]): entry for entry in matrices}
    for dj, entry in existing.items():
        if dj not in matrix:
            matrices.remove(entry)
        else:
            entry["python"] = _dq_array(sorted_versions(matrix[dj]))
    for dj in sorted_versions(matrix):
        if dj not in existing:
            table = tomlkit.table()
            table["django"] = _dq_array([dj])
            table["python"] = _dq_array(sorted_versions(matrix[dj]))
            matrices.append(table)

    # --- floors: only raised when dropping versions ---
    if plan.drops_python and all_py:
        project["requires-python"] = f">={all_py[0]}"
    if plan.drops_django and matrix:
        new_floor = sorted_versions(matrix)[0]
        deps = project["dependencies"]  # type: ignore[index]
        for i, dep in enumerate(deps):
            m = re.match(r"^Django\s*>=\s*(\d+\.\d+)", str(dep))
            if m and vkey(new_floor) > vkey(m.group(1)):
                deps[i] = f"Django>={new_floor}"

    return tomlkit.dumps(doc)


# ---------------------------------------------------------------------------
# ci.yml (ruamel.yaml round-trip; matrix generated from hatch matrix)
# ---------------------------------------------------------------------------


def _yaml() -> YAML:
    y = YAML()
    y.preserve_quotes = True
    y.width = 4096  # never wrap long lines
    y.indent(mapping=2, sequence=4, offset=2)
    return y


def _seq(values: list[str]) -> CommentedSeq:
    seq = CommentedSeq([DQ(v) for v in values])
    seq.fa.set_flow_style()
    return seq


def generate_ci_matrix(matrix: dict[str, list[str]]) -> tuple[list[str], list[str], list[dict[str, str]]]:
    """Derive CI axis values + excludes from the hatch matrix.

    The axes are the union of all Pythons/Djangos; every combination *not* in
    the hatch matrix becomes an ``exclude``. This makes drift impossible.
    """
    pythons = sorted_versions({p for pys in matrix.values() for p in pys})
    djangos = sorted_versions(matrix)
    allowed = {(dj, py) for dj, pys in matrix.items() for py in pys}
    excludes = [
        {"django-version": dj, "python-version": py} for dj in djangos for py in pythons if (dj, py) not in allowed
    ]
    return pythons, djangos, excludes


def edit_ci(text: str, matrix: dict[str, list[str]], *, newest_env: str | None = None) -> str:
    """Regenerate the test job's matrix (and pinned newest-combo references).

    ``newest_env`` (e.g. ``test.py3.15-6.1``) updates hardcoded env references
    in auxiliary jobs such as django-planet's ``migrations`` / ``test-databases``
    so DB jobs always run on the newest supported combo.
    """
    y = _yaml()
    doc = y.load(text)
    pythons, djangos, excludes = generate_ci_matrix(matrix)

    jobs = doc["jobs"]
    test_job = jobs["test"]
    m = test_job["strategy"]["matrix"]
    m["python-version"] = _seq(pythons)
    m["django-version"] = _seq(djangos)
    old_excludes = m.get("exclude") or []
    if excludes:
        ex_seq = CommentedSeq()
        for ex in excludes:
            cm = CommentedMap()
            cm["django-version"] = DQ(ex["django-version"])
            cm["python-version"] = DQ(ex["python-version"])
            # Preserve any comment attached to the same exclude in the source.
            for old in old_excludes:
                if (
                    str(old.get("django-version")) == ex["django-version"]
                    and str(old.get("python-version")) == ex["python-version"]
                    and old.ca.items
                ):
                    cm.ca.items.update(old.ca.items)
                    break
            ex_seq.append(cm)
        m["exclude"] = ex_seq
    elif "exclude" in m:
        del m["exclude"]

    if newest_env:
        _replace_env_refs(jobs, newest_env)

    buf = io.StringIO()
    y.dump(doc, buf)
    return buf.getvalue()


_ENV_REF_RE = re.compile(r"test\.py\d+\.\d+-\d+\.\d+")


def _replace_env_refs(node: object, newest_env: str) -> None:
    """Walk the YAML tree replacing pinned ``test.pyX.Y-A.B`` env references."""
    if isinstance(node, dict):
        for k, v in node.items():
            if isinstance(v, str) and _ENV_REF_RE.search(v):
                node[k] = _ENV_REF_RE.sub(newest_env, v)
            else:
                _replace_env_refs(v, newest_env)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            if isinstance(v, str) and _ENV_REF_RE.search(v):
                node[i] = _ENV_REF_RE.sub(newest_env, v)
            else:
                _replace_env_refs(v, newest_env)


def newest_combo(matrix: dict[str, list[str]]) -> tuple[str, str]:
    """Newest (python, django) combo present in the matrix."""
    dj = sorted_versions(matrix)[-1]
    py = sorted_versions(matrix[dj])[-1]
    return py, dj


# ---------------------------------------------------------------------------
# README / docs badges + prose (stable narrow regexes on prose, not structure)
# ---------------------------------------------------------------------------

_PY_BADGE_RE = re.compile(r"(https://img\.shields\.io/badge/python-)[^-\s)]*(-blue\.svg)")
_DJ_BADGE_RE = re.compile(r"(https://img\.shields\.io/badge/django-)[^-\s)]*(-%2344B78B)")
_PROSE_RE = re.compile(
    r"Compatible with Django (?P<dlo>\d+\.\d+) to (?P<dhi>\d+\.\d+)"
    r"(?: and Python (?P<plo>\d+\.\d+) to (?P<phi>\d+\.\d+))?"
)


def _badge_versions(versions: list[str], sep: str) -> str:
    return sep.join(versions)


def edit_docs_badges(text: str, matrix: dict[str, list[str]]) -> str:
    """Update shields.io badge URLs and the 'Compatible with …' sentence."""
    pythons = sorted_versions({p for pys in matrix.values() for p in pys})
    djangos = sorted_versions(matrix)

    # Python badge uses %20%7C%20, Django badge uses %20|%20 (as in the repos).
    text = _PY_BADGE_RE.sub(lambda m: m.group(1) + _badge_versions(pythons, "%20%7C%20") + m.group(2), text)
    text = _DJ_BADGE_RE.sub(lambda m: m.group(1) + _badge_versions(djangos, "%20|%20") + m.group(2), text)

    def _prose(m: re.Match[str]) -> str:
        s = f"Compatible with Django {djangos[0]} to {djangos[-1]}"
        if m.group("plo"):
            s += f" and Python {pythons[0]} to {pythons[-1]}"
        return s

    return _PROSE_RE.sub(_prose, text)


# ---------------------------------------------------------------------------
# CONTRIBUTING.md test-env list
# ---------------------------------------------------------------------------

_ENV_HEADER_RE = re.compile(r"(\*\*Available test environments:\*\*\n)(.*?)(\n\n|\Z)", re.DOTALL)


def render_env_list(matrix: dict[str, list[str]]) -> str:
    """Group consecutive Django versions sharing the same Python set.

    Matches the house style::

        - Python 3.12 with Django 4.2
        - Python 3.12-3.13 with Django 5.0, 5.1
        - Python 3.12-3.14 with Django 5.2, 6.0, 6.1
    """
    groups: list[tuple[list[str], list[str]]] = []
    for dj in sorted_versions(matrix):
        pys = sorted_versions(matrix[dj])
        if groups and groups[-1][0] == pys:
            groups[-1][1].append(dj)
        else:
            groups.append((pys, [dj]))
    lines = []
    for pys, djs in groups:
        py_label = pys[0] if len(pys) == 1 else f"{pys[0]}-{pys[-1]}"
        lines.append(f"- Python {py_label} with Django {', '.join(djs)}")
    return "\n".join(lines)


def edit_contributing(text: str, matrix: dict[str, list[str]]) -> str:
    """Regenerate the 'Available test environments' bullet list."""
    body = render_env_list(matrix)

    def _sub(m: re.Match[str]) -> str:
        return m.group(1) + "\n" + body + m.group(3)

    new_text, n = _ENV_HEADER_RE.subn(_sub, text)
    if n == 0:
        raise ValueError("CONTRIBUTING.md has no '**Available test environments:**' section")
    return new_text


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------


@dataclass
class EditResult:
    files: dict[str, str]
    matrix: dict[str, list[str]]

    @property
    def changed_paths(self) -> list[str]:
        return sorted(self.files)


def apply_plan(
    plan: ChangePlan,
    *,
    pyproject_text: str,
    ci_text: str,
    readme_text: str,
    index_text: str | None,
    contributing_text: str | None,
) -> EditResult:
    """Apply the whole plan across files; returns only files that changed."""
    new_pyproject = edit_pyproject(pyproject_text, plan)
    doc = tomlkit.parse(new_pyproject)
    matrix = read_matrix(doc)

    py_new, dj_new = newest_combo(matrix)
    new_ci = edit_ci(ci_text, matrix, newest_env=f"test.py{py_new}-{dj_new}")

    files: dict[str, str] = {}
    if new_pyproject != pyproject_text:
        files["pyproject.toml"] = new_pyproject
    if new_ci != ci_text:
        files[".github/workflows/ci.yml"] = new_ci

    new_readme = edit_docs_badges(readme_text, matrix)
    if new_readme != readme_text:
        files["README.md"] = new_readme
    if index_text is not None:
        new_index = edit_docs_badges(index_text, matrix)
        if new_index != index_text:
            files["docs/index.md"] = new_index
    if contributing_text is not None:
        new_contrib = edit_contributing(contributing_text, matrix)
        if new_contrib != contributing_text:
            files["CONTRIBUTING.md"] = new_contrib

    return EditResult(files=files, matrix=matrix)
