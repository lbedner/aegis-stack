"""The framework's component and service tables, rendered from the specs.

The README and the docs index pages each carry a table between markers
(``<!-- aegis:components -->`` ... ``<!-- /aegis:components -->``); a
part added, renamed or described anew shows in all of them at once.
``make readme`` writes them, and ``tests/core/test_catalog_docs.py``
fails when one has drifted.
"""

import re
import subprocess
from pathlib import Path
from typing import Any

import yaml

from aegis.constants import (
    DOCS_BASE_URL,
    STOCK_DESCRIPTION,
    AnswerKeys,
    ComponentNames,
    StorageBackends,
)
from aegis.core.components import COMPONENTS, ComponentType
from aegis.core.plugins.spec import PluginSpec
from aegis.core.services import SERVICES

ROOT = Path(__file__).resolve().parents[2]
FILES = (
    ROOT / "README.md",
    ROOT / "docs" / "components" / "index.md",
    ROOT / "docs" / "services" / "index.md",
)
KINDS = ("components", "services")
HEADERS = {"components": "Component", "services": "Service"}
ALWAYS = "![Always](https://img.shields.io/badge/-always_on-2ea043)"
OPTIONAL = "![Optional](https://img.shields.io/badge/-optional-blue)"
EXPERIMENTAL = "![Experimental](https://img.shields.io/badge/-experimental-orange)"
# The CLI is always there and has no spec of its own.
CLI_ROW = (
    f"| **[CLI]({DOCS_BASE_URL}cli-reference/)** "
    f"| Typer, first-class system interface | {ALWAYS} |"
)


# A generated project's README section listing what it has. No ``aegis:``
# in it: that prefix marks a template's policy annotation, which never
# reaches a rendered file.
PARTS_START = "<!-- what-it-has -->"
PARTS_END = "<!-- /what-it-has -->"


def start(kind: str) -> str:
    return f"<!-- aegis:{kind} -->"


def end(kind: str) -> str:
    return f"<!-- /aegis:{kind} -->"


def _core(spec: PluginSpec) -> bool:
    return spec.type is ComponentType.CORE


def _row(spec: PluginSpec) -> str:
    badge = ALWAYS if _core(spec) else OPTIONAL
    if spec.experimental:
        badge = f"{badge} {EXPERIMENTAL}"
    return f"| **[{spec.display_title}]({spec.docs_url})** | {spec.description} | {badge} |"


def table(kind: str) -> str:
    """The ``kind`` table: always-on parts first, then the rest by title."""
    specs = (COMPONENTS if kind == "components" else SERVICES).values()
    rows = [
        _row(s) for s in sorted(specs, key=lambda s: (not _core(s), s.display_title))
    ]
    if kind == "components":
        rows.insert(1, CLI_ROW)  # beside the backend it serves
    head = f"| {HEADERS[kind]} | What you get | |\n|---|---|---|"
    return "\n".join([head, *rows])


def rendered(text: str) -> str:
    """``text`` with each table between its markers rendered afresh."""
    for kind in KINDS:
        block = re.compile(
            rf"{re.escape(start(kind))}.*?{re.escape(end(kind))}", re.DOTALL
        )
        filled = f"{start(kind)}\n{table(kind)}\n{end(kind)}"
        text = block.sub(lambda _, block_text=filled: block_text, text)
    return text


def _answers(project: Path) -> dict[str, Any]:
    path = project / AnswerKeys.ANSWERS_FILENAME
    return (
        yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    ) or {}


def installed(project: Path) -> list[PluginSpec]:
    """The components and services ``project`` has, by its answers: every
    always-on component, and each part whose ``include_<name>`` is on."""
    on = {key for key, value in _answers(project).items() if value is True}
    return [
        spec
        for spec in [*COMPONENTS.values(), *SERVICES.values()]
        if _core(spec) or f"include_{spec.name}" in on
    ]


def _part_line(spec: PluginSpec) -> str:
    reach = f" ({spec.readme.reach})" if spec.readme.reach else ""
    return f"- **{spec.display_title}**: {spec.description}{reach}"


def _and(names: list[str]) -> str:
    return " and ".join(filter(None, [", ".join(names[:-1]), *names[-1:]]))


def _mention(spec: PluginSpec, answers: dict[str, Any]) -> str:
    """``spec`` inside a sentence; a database is named by its engine."""
    if spec.name == ComponentNames.DATABASE:
        postgres = answers.get(AnswerKeys.DATABASE_ENGINE) == StorageBackends.POSTGRES
        return "PostgreSQL" if postgres else "SQLite"
    return spec.readme.mention or spec.display_title


def opening(specs: list[PluginSpec], answers: dict[str, Any]) -> str:
    """One sentence on what a project is, from what it has: its services,
    then its optional components."""
    sentence = "An Aegis Stack application"
    services = [s.display_title for s in specs if SERVICES.get(s.name) is s]
    if services:
        plural = "s" if len(services) > 1 else ""
        sentence += f" with the {_and(services)} service{plural},"
    sentence += " on FastAPI"
    optional = [s for s in specs if COMPONENTS.get(s.name) is s and not _core(s)]
    if optional:
        sentence += f" with {_and([_mention(s, answers) for s in optional])}"
    return f"{sentence}."


def _wants_opening(readme: str, answers: dict[str, Any]) -> bool:
    """Not where the title already has a sentence under it: one the owner
    typed, or the stock one that earlier versions printed."""
    typed = answers.get("project_description", STOCK_DESCRIPTION)
    return typed == STOCK_DESCRIPTION and STOCK_DESCRIPTION not in readme


def parts_list(specs: list[PluginSpec]) -> str:
    """A project's README section: its components, then its services, then
    what to do first with each service."""
    lines: list[str] = []
    for heading, kind in (("Components", COMPONENTS), ("Services", SERVICES)):
        mine = [s for s in specs if s.name in kind and kind[s.name] is s]
        if mine:
            lines += [f"### {heading}", "", *map(_part_line, mine), ""]
    if steps := [f"- {step}" for s in specs for step in s.readme.first_steps]:
        lines += ["### First Steps", "", *steps, ""]
    lines.append(
        "Each part's routes, jobs and tables: the docs' *What It Is Made Of* "
        "page (`stack.md`), read from the code when the docs are built."
    )
    return "\n".join(lines)


def env_example_groups(text: str) -> dict[str, list[tuple[str, bool]]]:
    """The `.env.example`'s `# ====` groups and their variables, in file
    order. Each variable is ``(name, is_set)``: a ``NAME=value`` line is
    set, the commented-out ``# NAME=value`` lines are optional."""
    groups: dict[str, list[tuple[str, bool]]] = {}
    lines = text.splitlines()
    index = 0
    while index + 2 < len(lines):
        if lines[index].startswith("# ====") and lines[index + 2].startswith("# ===="):
            name = lines[index + 1].lstrip("# ").strip()
            index += 3
            variables: list[tuple[str, bool]] = []
            while index < len(lines) and not lines[index].startswith("# ===="):
                line = lines[index]
                if match := re.match(r"^([A-Z_][A-Z0-9_]*)=", line):
                    variables.append((match[1], True))
                elif match := re.match(r"^#\s*([A-Z_][A-Z0-9_]*)=", line):
                    variables.append((match[1], False))
                index += 1
            groups[name] = variables
        else:
            index += 1
    return groups


def configuration_section(
    specs: list[PluginSpec], groups: dict[str, list[tuple[str, bool]]]
) -> str:
    """The README's Configuration section: one line per env group the
    selected specs name, with the variables the project's `.env.example`
    lists under its heading — set first, then the commented-out ones as
    optional. A group the `.env.example` does not have is left out."""
    names: list[str] = []
    for spec in specs:
        for group in spec.readme.env_groups:
            if group in groups and group not in names:
                names.append(group)
    if not names:
        return ""
    lines = [
        "### Configuration",
        "",
        "Everything lives in `.env`; `.env.example` is the complete, commented "
        "list. By group:",
        "",
    ]
    for name in names:
        set_vars = [f"`{var}`" for var, is_set in groups[name] if is_set]
        optional = [f"`{var}`" for var, is_set in groups[name] if not is_set]
        parts = []
        if set_vars:
            parts.append(f"set: {', '.join(set_vars)}")
        if optional:
            parts.append(f"optional: {', '.join(optional)}")
        detail = "; ".join(parts)
        lines.append(f"- **{name}**: {detail}" if detail else f"- **{name}**")
    return "\n".join(lines)


def _git_ignored(project: Path, folders: list[Path]) -> set[str]:
    """Return relative POSIX paths (without trailing slash) ignored by git."""
    if not folders:
        return set()
    rel_paths = [f"{p.relative_to(project).as_posix()}/" for p in folders]
    try:
        res = subprocess.run(
            ["git", "-C", str(project), "check-ignore", "--stdin", "-z"],
            input="\0".join(rel_paths) + "\0",
            text=True,
            capture_output=True,
            check=False,
        )
    except OSError:
        return set()
    if res.returncode not in (0, 1) or not res.stdout:
        return set()
    return {entry.rstrip("/") for entry in res.stdout.split("\0") if entry}


def project_tree(project: Path) -> str:
    """Render the project's folders, annotating folders owned by a spec."""
    from .plugins.compat import _installed_plugins
    from .plugins.discovery import discover_plugins

    answers = _answers(project)
    names = _installed_plugins(answers)
    plugins = (
        [spec for spec in discover_plugins() if spec.name in names] if names else []
    )
    owners: dict[str, str] = {}
    for spec in [*COMPONENTS.values(), *SERVICES.values(), *plugins]:
        paths = [
            spec.marker_path,
            *spec.template_files,
            *spec.files.primary,
            *(path for group in spec.files.extras.values() for path in group),
        ]
        for path in paths:
            parts = Path(path).parts
            if (
                len(parts) == 3
                and parts[:2] in (("app", "components"), ("app", "services"))
                and (project / path).is_dir()
            ):
                owners[path.rstrip("/")] = spec.display_title

    lines = [f"{answers.get(AnswerKeys.PROJECT_SLUG) or project.name}/"]

    def walk(directory: Path, prefix: str) -> None:
        candidates = sorted(
            (
                p
                for p in directory.iterdir()
                if p.is_dir() and not p.name.startswith(".") and p.name != "__pycache__"
            ),
            key=lambda p: p.name,
        )
        ignored = _git_ignored(project, candidates)
        folders = [
            p for p in candidates if p.relative_to(project).as_posix() not in ignored
        ]
        for index, folder in enumerate(folders):
            last = index == len(folders) - 1
            relative = folder.relative_to(project).as_posix()
            note = f"  # {owners[relative]}" if relative in owners else ""
            lines.append(f"{prefix}{'└── ' if last else '├── '}{folder.name}/{note}")
            if relative in ("app", "app/components", "app/services"):
                walk(folder, prefix + ("    " if last else "│   "))

    walk(project, "")
    return "\n".join(lines)


def fill_readme(project: Path) -> None:
    """``project``'s README with what it has between its parts markers;
    a README without them (rewritten by its owner) is left alone."""
    readme = project / "README.md"
    if not readme.exists():
        return
    text = readme.read_text(encoding="utf-8")
    if PARTS_START not in text:
        return
    block = re.compile(rf"{re.escape(PARTS_START)}.*?{re.escape(PARTS_END)}", re.DOTALL)
    answers = _answers(project)
    specs = installed(project)
    slug = answers.get("project_slug") or project.name
    listed = parts_list(specs).replace("<project_slug>", slug)
    if _wants_opening(text, answers):
        listed = f"{opening(specs, answers)}\n\n{listed}"
    env_example = project / ".env.example"
    groups = (
        env_example_groups(env_example.read_text(encoding="utf-8"))
        if env_example.exists()
        else {}
    )
    if section := configuration_section(specs, groups):
        listed += f"\n\n{section}"
    listed += f"\n\n## Project Structure\n\n```\n{project_tree(project)}\n```"
    filled = f"{PARTS_START}\n{listed}\n{PARTS_END}"
    readme.write_text(block.sub(lambda _: filled, text), encoding="utf-8")


def main() -> None:
    for path in FILES:
        path.write_text(rendered(path.read_text(encoding="utf-8")), encoding="utf-8")


if __name__ == "__main__":
    main()
