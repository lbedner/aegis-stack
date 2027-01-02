"""A template read as the Python it renders to, without rendering it."""

import re


def without_jinja(text: str) -> str:
    """Jinja blanked in place, so that a ``.py.jinja`` parses as Python and
    its lines keep their numbers."""

    def blank(tag: re.Match[str]) -> str:
        return "\n" * tag[0].count("\n")

    text = re.sub(r"\{#.*?#\}|\{%.*?%\}", blank, text, flags=re.S)
    return re.sub(r"\{\{.*?\}\}", "JINJA", text, flags=re.S)
