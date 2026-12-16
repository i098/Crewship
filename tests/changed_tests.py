"""Make a plain `pytest` run only the tests that the change touches.

The change is every file that differs from the merge base with origin/main (committed, staged
or not) plus untracked files. A test file is touched when it changed, when it imports a changed
module directly or through other modules of this repository, or when it or a module it imports
names a changed file. The whole suite runs when CI or TEST_ALL is set, when no merge base is
found, when nothing changed, when a shared file changed, or when no collected test is touched.
A run that names test files, node ids, -k, --lf or testmon is left as it is.
"""

import ast
import functools
import os
import re
import subprocess
from pathlib import Path

import pytest

SHARED = re.compile(
    r"(^|/)(conftest\.py|pyproject\.toml|uv\.lock|setup\.cfg|pytest\.ini|tox\.ini"
    r"|requirements[^/]*\.(txt|lock|in)|\.python-version)$"
)


def _git(root, *args):
    return subprocess.run(
        ["git", *args], cwd=root, capture_output=True, text=True, check=True
    ).stdout


def changed_files(root):
    for ref in ("origin/main", "origin/HEAD"):
        try:
            base = _git(root, "merge-base", "HEAD", ref).strip()
        except subprocess.CalledProcessError:
            continue
        out = _git(root, "diff", "--name-only", "--no-renames", base, "--")
        out += _git(root, "ls-files", "--others", "--exclude-standard")
        return base, sorted(set(filter(None, out.splitlines())))
    return None, None


def _module_names(rel):
    parts = list(Path(rel).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return {".".join(parts[i:]) for i in range(len(parts))}


def _imports(rel, text):
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return set()
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split(".")
                names.update(".".join(parts[: i + 1]) for i in range(len(parts)))
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                pkg = list(Path(rel).parent.parts)
                pkg = pkg[: len(pkg) - node.level + 1] if node.level > 1 else pkg
                head = ".".join(pkg + ([node.module] if node.module else []))
            else:
                head = node.module or ""
            if head:
                names.add(head)
            names.update(f"{head}.{a.name}".lstrip(".") for a in node.names)
    return names


def touched_files(root, changed):
    """Absolute paths of the .py files the change touches, or None for "run everything"."""
    sources = {}
    for rel in _git(
        root, "ls-files", "--cached", "--others", "--exclude-standard", "*.py"
    ).splitlines():
        try:
            sources[rel] = (root / rel).read_text(errors="replace")
        except OSError:
            pass
    by_name = {}
    for rel in set(sources) | {c for c in changed if c.endswith(".py")}:
        for name in _module_names(rel):
            by_name.setdefault(name, set()).add(rel)
    importers = {}
    for rel, text in sources.items():
        for name in _imports(rel, text):
            for target in by_name.get(name, ()):
                importers.setdefault(target, set()).add(rel)
    seeds = {c for c in changed if c.endswith(".py")}
    for c in changed:
        base = Path(c).name
        if base != "__init__.py":
            seeds.update(rel for rel, text in sources.items() if base in text)
    touched, todo = set(), list(seeds)
    while todo:
        rel = todo.pop()
        if rel not in touched:
            touched.add(rel)
            todo.extend(importers.get(rel, ()))
    return {(root / rel).resolve() for rel in touched}


@functools.cache
def plan(start):
    """(reason to run everything, None) or (summary, touched paths)."""
    if os.environ.get("CI") or os.environ.get("TEST_ALL"):
        return "CI or TEST_ALL is set", None
    try:
        root = Path(_git(start, "rev-parse", "--show-toplevel").strip())
        base, changed = changed_files(root)
    except (OSError, subprocess.CalledProcessError):
        return "git could not list the change", None
    if changed is None:
        return "no merge base with origin/main", None
    if not changed:
        return "no file changed", None
    shared = [c for c in changed if SHARED.search(c)]
    if shared:
        return f"shared file {shared[0]} changed", None
    return f"{len(changed)} changed files since {base[:9]}", touched_files(root, changed)


def _plan_for(config):
    workerinput = getattr(config, "workerinput", None)
    if workerinput is not None and "changed_tests_plan" in workerinput:
        why, touched = workerinput["changed_tests_plan"]
        return why, None if touched is None else {Path(p) for p in touched}
    return plan(config.rootpath)


@pytest.hookimpl(optionalhook=True)
def pytest_configure_node(node):
    """Compute the plan once on the xdist controller so workers never diverge."""
    if _targeted(node.config):
        return
    why, touched = plan(node.config.rootpath)
    node.workerinput["changed_tests_plan"] = (
        why,
        None if touched is None else sorted(str(p) for p in touched),
    )


def pytest_report_header(config):
    if not _targeted(config):
        why, touched = _plan_for(config)
        suffix = "; running the full suite" if touched is None else "; TEST_ALL=1 runs all tests"
        return f"changed-only: {why}{suffix}"


def _targeted(config):
    args = [str(a) for a in config.invocation_params.args]
    if (
        any("testmon" in a for a in args)
        or config.getoption("keyword", "")
        or config.getoption("lf", False)
    ):
        return True
    return any("::" in a or os.path.isfile(a) for a in config.args)


def pytest_collection_modifyitems(config, items):
    if not items or _targeted(config):
        return
    why, touched = _plan_for(config)
    say = config.pluginmanager.get_plugin("terminalreporter")
    keep = [i for i in items if touched is not None and Path(i.path).resolve() in touched]
    if not keep:
        why = why if touched is None else f"{why}, but no collected test is touched"
        if say:
            say.write_line(f"changed-only: {why}; running all {len(items)} tests")
        return
    drop = [i for i in items if i not in keep]
    config.hook.pytest_deselected(items=drop)
    items[:] = keep
    if say:
        files = len({i.path for i in keep})
        total = len(keep) + len(drop)
        say.write_line(
            f"changed-only: {why}; {len(keep)} tests in {files} files. TEST_ALL=1 runs all {total}"
        )
