"""A command that has said why it stops says nothing more."""

import ast
from pathlib import Path


def test_no_command_reports_its_own_exit_as_a_failure() -> None:
    """``typer.Exit`` is an ``Exception``: a handler that does not tell them
    apart adds "failed: 1" below the reason."""
    caught = [
        f"{path}:{node.lineno}"
        for path in sorted(Path("aegis/commands").glob("*.py"))
        for node in ast.walk(ast.parse(path.read_text()))
        if isinstance(node, ast.Try)
        and any("raise typer.Exit" in ast.unparse(each) for each in node.body)
        and (takes := [ast.unparse(h.type) for h in node.handlers if h.type])
        and "Exception" in takes
        and "typer.Exit" not in takes
        # One that tells them apart itself, having more to do.
        and "isinstance(e, typer.Exit)" not in ast.unparse(node.handlers[-1])
    ]
    assert caught == []
