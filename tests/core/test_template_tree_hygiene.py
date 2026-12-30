"""Structural invariants for the Copier template tree.

These are cheap whole-tree scans that catch a class of bug no per-file test
would: a file that looks authoritative but never reaches a generated
project.
"""

from __future__ import annotations

import re

import pytest
from jinja2 import Environment, FileSystemLoader, TemplateSyntaxError

from aegis.constants import AnswerKeys
from aegis.core.component_files import get_template_path
from aegis.core.components import COMPONENTS
from aegis.core.services import SERVICES
from tests.core._templates import PROJECT

JINJA_SUFFIX = ".jinja"


def test_every_template_parses() -> None:
    """Parsing is not rendering: it needs no answers, so it catches a broken
    tag in any template, including ones no other test renders. Without it one
    only surfaces when someone generates a project, as ``tag name expected``
    with no file named. The classic way in is a comment that talks about
    Jinja: ``{%`` inside a comment is still a tag to the parser."""
    root = get_template_path()
    env = Environment(loader=FileSystemLoader(str(root)))
    broken = []
    for path in root.rglob(f"*{JINJA_SUFFIX}"):
        try:
            env.get_template(str(path.relative_to(root)))
        except TemplateSyntaxError as exc:
            broken.append(f"{path.relative_to(root)}:{exc.lineno}: {exc.message}")
    assert broken == []


@pytest.mark.parametrize(
    ("pattern", "suffixes"),
    [
        # The project's command is its own slug. ``init my-app`` is a sample
        # name the reader chooses.
        (r"(?<![\w/-])(?<!init )my-app [a-z]", (".py", ".html", ".md")),
        # It returns a name and creates no file, so another process can make
        # it first (CodeQL py/insecure-temporary-file, #1253).
        (r"tempfile\.mktemp\(", (".py",)),
        # Copier's answers are booleans: against a string they are never equal.
        (r"== [\"']yes[\"']", (".jinja",)),
    ],
)
def test_nothing_ships(pattern: str, suffixes: tuple[str, ...]) -> None:
    tree = PROJECT
    found = [
        f"{path.relative_to(tree)}:{n}"
        for path in sorted(tree.rglob("*"))
        if path.name.endswith((*suffixes, *(f"{each}.jinja" for each in suffixes)))
        for n, line in enumerate(path.read_text().splitlines(), 1)
        if re.search(pattern, line)
    ]
    assert found == []


def _covers(rel: str, owned: list[str]) -> bool:
    return any(
        rel == entry or rel.startswith(entry.rstrip("/") + "/") for entry in owned
    )


def test_a_plain_file_importing_a_service_module_is_owned_by_that_service() -> None:
    """A plain file whose top-level imports reach into a service must be
    listed in that service's file manifest.

    Service files are pruned from stacks that don't select the service. A
    plain ``.py`` cannot gate its imports the way a ``.jinja`` can, so if it
    imports a pruned module without itself being pruned, it ships everywhere
    and breaks collection on every stack without the service - which is
    exactly how the whole CI stack matrix goes red at once.
    """
    ownership: dict[str, list[str]] = {}
    for service_name, spec in SERVICES.items():
        entries = [*spec.template_files, *spec.files.primary]
        # Option-gated groups (voice, rag, ...) render empty or vanish with
        # their option, so files in them are pruned too - they are owned,
        # just conditionally.
        for group in spec.files.extras.values():
            entries += group
        # Another plugin's files keyed on this service go with it too
        # (mcp's activity and tokens, keyed on the database).
        key = AnswerKeys.include_key(service_name)
        for other in {**SERVICES, **COMPONENTS}.values():
            entries += other.files.extras.get(key, [])
        ownership[service_name] = entries

    tree = PROJECT
    violations: list[str] = []
    for path in sorted(tree.rglob("*.py")):
        rel = str(path.relative_to(tree))
        for line in path.read_text(errors="replace").splitlines():
            if not (line.startswith("from app.") or line.startswith("import app.")):
                continue
            module = line.split()[1]
            module_rel = module.replace(".", "/")
            for service_name, owned in ownership.items():
                imported_is_owned = _covers(f"{module_rel}.py", owned) or _covers(
                    module_rel, owned
                )
                if imported_is_owned and not _covers(rel, owned):
                    violations.append(
                        f"{rel} imports {module} ({service_name}-owned) but is "
                        f"not in the {service_name} file manifest"
                    )
    assert not violations, (
        "These plain files ship to every stack but import service-pruned "
        "modules:\n  " + "\n  ".join(sorted(set(violations)))
    )


def test_no_file_is_shadowed_by_a_jinja_twin() -> None:
    """A file may ship as ``X`` or as ``X.jinja``, never both.

    Copier strips the ``.jinja`` suffix, so a pair renders to the same
    destination and one silently overwrites the other. Which one wins is
    decided by directory walk order, not by intent, and the loser looks
    like live source: editing it changes nothing in generated projects.
    """
    tree = PROJECT
    shadowed = [
        str(path.relative_to(tree))
        for path in tree.rglob(f"*{JINJA_SUFFIX}")
        if path.with_suffix("").exists()
    ]
    assert not shadowed, (
        "These paths ship as both a plain file and a .jinja template; "
        "both render to the same destination and one silently wins:\n  "
        + "\n  ".join(shadowed)
    )
