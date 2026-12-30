"""A command imports what it needs inside its body, so a wrong name fails
only when someone types it: ``ai providers`` and its siblings once reached
one package short, and died before doing anything."""

import ast
from collections.abc import Iterator
from pathlib import Path

import pytest

import app.cli
from tests._conformance import CONFORMANCE

pytestmark = CONFORMANCE

ROOT = Path(app.cli.__file__).parents[2]
FILES = sorted(Path(app.cli.__file__).parent.rglob("*.py"))


def _unguarded(node: ast.AST) -> Iterator[ast.ImportFrom]:
    """Each ``from`` import under ``node``, less those in a ``try``, which
    says what it does without the module."""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.ImportFrom):
            yield child
        elif not isinstance(child, ast.Try):
            yield from _unguarded(child)


@pytest.mark.parametrize("path", FILES, ids=lambda p: str(p.relative_to(ROOT)))
def test_every_name_a_command_imports_is_there(path: Path) -> None:
    package = ".".join(path.relative_to(ROOT).parent.parts)
    for node in _unguarded(ast.parse(path.read_text())):
        if node.level or (node.module or "").startswith("app."):
            alone = compile(ast.Module([node], []), str(path), "exec")
            exec(alone, {"__package__": package})  # noqa: S102 - the app's own line


@pytest.mark.parametrize("path", FILES, ids=lambda p: str(p.relative_to(ROOT)))
def test_a_command_prints_on_the_themes_console(path: Path) -> None:
    """``rich.print`` colors every number, and a stored ``:x:`` comes out as
    an emoji."""
    own = [n for n in _unguarded(ast.parse(path.read_text())) if n.module == "rich"]
    assert "print" not in [name.name for node in own for name in node.names]
