"""The template's own Python, read without generating a project."""

import ast
import re
from collections.abc import Iterator
from pathlib import Path

from aegis.core.component_files import PROJECT_SLUG_PLACEHOLDER, get_template_path

PROJECT = get_template_path() / PROJECT_SLUG_PLACEHOLDER
APP = PROJECT / "app"


def without_jinja(text: str) -> str:
    """Jinja blanked in place, so that a ``.py.jinja`` parses as Python and
    its lines keep their numbers."""

    def blank(tag: re.Match[str]) -> str:
        return "\n" * tag[0].count("\n")

    text = re.sub(r"\{#.*?#\}|\{%.*?%\}", blank, text, flags=re.S)
    return re.sub(r"\{\{.*?\}\}", "JINJA", text, flags=re.S)


def modules(root: Path = APP) -> Iterator[tuple[Path, ast.Module]]:
    """Each module under ``root``, parsed; one too woven with tags to be
    Python is left out."""
    for path in sorted(root.rglob("*")):
        if path.name.endswith((".py", ".py.jinja")) and "__pycache__" not in path.parts:
            text = path.read_text()
            try:
                yield (
                    path,
                    ast.parse(without_jinja(text) if path.suffix == ".jinja" else text),
                )
            except SyntaxError:
                continue
