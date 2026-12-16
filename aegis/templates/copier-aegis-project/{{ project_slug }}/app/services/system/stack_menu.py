"""The stack tools: composing a new stack by the rules ``aegis init``
enforces (``app.core.stack_menu``, the generator's own check), and the
line naming them in an agent's map (``mapped``). One question each, as the
API asks them (``/api/v1/stack-menu``, its ``parts`` and ``check``) and the
CLI (``stack-menu``): the menu in brief (``stack_menu``), one part whole
(``stack_part``), a selection checked into its command (``stack_check``).
One function answering all three sent a script a union of four shapes
whose fields share names, and a script reading the menu's services was
refused by the sandbox's type check (2026-12-14)."""

from pydantic import BaseModel

from app.core.figures import FIGURES, absent
from app.core.stack_menu import (
    MENU,
    SelectionError,
    build_replay_command,
    checked_selection,
)
from app.core.tools import Refused, register_tool


class Option(BaseModel):
    """What a part's brackets take on one axis (``ai[sqlite]``)."""

    model_config = FIGURES

    name: str
    mode: str
    choices: list[str]
    default: str | list[str] | bool | None = absent()


class Part(BaseModel):
    """A component or service ``aegis init`` offers, whole."""

    model_config = FIGURES

    name: str
    title: str
    group: str
    description: str
    experimental: bool
    requires: list[str]
    recommends: list[str]
    requires_services: list[str]
    conflicts: list[str]
    options: list[Option]
    docs: str


class PartBrief(BaseModel):
    """A part as the menu lists it: ``part`` reads it whole."""

    model_config = FIGURES

    name: str
    group: str
    description: str
    requires: list[str]
    options: list[str]


class Rule(BaseModel):
    """A rule between parts: a selection ``init`` refuses, or what a
    choice brings (``brings``), with a selection that shows it."""

    model_config = FIGURES

    name: str
    kind: str
    reads: list[str]
    says: str
    example: dict[str, str]
    brings: str | None = absent()


class Blueprint(BaseModel):
    """A named starting point, as the selection it builds."""

    model_config = FIGURES

    slug: str
    title: str
    description: str
    components: list[str]
    services: list[str]


class Python(BaseModel):
    model_config = FIGURES

    versions: list[str]
    default: str


# The project name a selection is checked under when none is given.
DEFAULT_NAME = "my-app"
# What a check with nothing to check says.
NOTHING_CHOSEN = (
    "Nothing to check: give components, services, a blueprint or a Python "
    "version. The menu is stack_menu."
)

# How to compose one with someone: in the menu's answer, so it is read
# when the work starts and costs nothing on any other turn.
GUIDE = (
    "When the request does not say what the stack is for, ask before "
    "naming parts; when it does, propose. Start from the least "
    "that does it: backend and frontend are in every stack, a component is "
    "infrastructure (worker, scheduler, database, redis), a service is a "
    "capability (auth, ai, payment) that brings the components it requires. "
    "Add a part only for a need they stated, and say what it brings with "
    "it; say plainly when they do not need one (a scheduled job needs the "
    "scheduler, not a worker). Read a part whole before offering its "
    "options, and give each option's default; a database engine with no "
    "default follows the stack's database. A rule here says why a "
    "selection is refused or what a choice adds: explain from it, not from "
    "memory. Check the selection again after each change, as stack_check's "
    "description says, with the rule and what would fix a refused one. "
    "You write the selection: never ask them to spell bracket syntax. "
    "When a check names missing components, offer both fixes: add them, or leave "
    "components out so the services bring their own. Do not offer a part "
    "that would run nothing (inference[no_chat] with no speech, hearing "
    "or embeddings server)."
)


class Menu(BaseModel):
    """What a new stack can be made of, and how to compose one."""

    model_config = FIGURES

    guide: str
    python: Python
    blueprints: list[Blueprint]
    components: list[PartBrief]
    services: list[PartBrief]
    rules: list[Rule]


class Buildable(BaseModel):
    """A selection ``init`` builds: the command, and every part it makes."""

    model_config = FIGURES

    command: str
    components: list[str]
    services: list[str]


class Blocked(BaseModel):
    """A selection ``init`` refuses: each rule it breaks, and the
    components that would satisfy its services."""

    model_config = FIGURES

    rules: list[str]
    missing: list[str]


PARTS = {
    part["name"]: part for kind in ("components", "services") for part in MENU[kind]
}


def _brief(part: dict) -> PartBrief:
    return PartBrief(
        name=part["name"],
        group=part["group"],
        description=part["description"],
        requires=part["requires"],
        options=[option["name"] for option in part["options"]],
    )


def menu() -> Menu:
    """The menu in brief."""
    return Menu(
        guide=GUIDE,
        python=Python(**MENU["python"]),
        blueprints=[Blueprint(**blueprint) for blueprint in MENU["blueprints"]],
        components=[_brief(part) for part in MENU["components"]],
        services=[_brief(part) for part in MENU["services"]],
        rules=[Rule(**rule) for rule in MENU["rules"]],
    )


def part_named(name: str) -> Part:
    """One part whole. Raises ``ValueError`` naming the parts there are."""
    if name not in PARTS:
        raise ValueError(f"No part {name!r}; known: {', '.join(PARTS)}")
    return Part(**PARTS[name])


def check(
    components: str | None = None,
    services: str | None = None,
    blueprint: str | None = None,
    python_version: str | None = None,
    name: str | None = None,
) -> Buildable | Blocked:
    """A selection as ``aegis init`` would take it; a blank is not given."""
    name = name or DEFAULT_NAME
    version = python_version or None
    try:
        built, kept = checked_selection(
            name,
            components or None,
            services or None,
            python_version=version,
            blueprint=blueprint or None,
        )
    except SelectionError as exc:
        return Blocked(rules=exc.rules, missing=exc.missing)
    command = build_replay_command(name, built, kept, version)
    return Buildable(command=command, components=built, services=kept)


def check_given(**selection: str | None) -> Buildable | Blocked | None:
    """``check``, or None where nothing but a name is chosen: the one test
    of whether a selection was given."""
    chosen = (value for field, value in selection.items() if field != "name")
    return check(**selection) if any(chosen) else None


async def stack_menu() -> Menu:
    """What a new Aegis stack can be made of, and how to compose one: its
    ``guide`` (how to put a stack together, read whole first), each
    component and service with the names of its options, the blueprints,
    the Python versions, and the rules between parts (what ``init``
    refuses and what a choice brings, each with an example). A part whole
    is ``stack_part``; a selection checked is ``stack_check``."""
    return menu()


async def stack_part(name: str) -> Part | Refused:
    """One part of a new Aegis stack whole (``ai``): every option with its
    choices and default, what it requires, recommends and conflicts with.
    A name there is not is refused, naming the parts there are."""
    try:
        return part_named(name)
    except ValueError as exc:
        return Refused(error=str(exc))


async def stack_check(
    components: str | None = None,
    services: str | None = None,
    blueprint: str | None = None,
    python_version: str | None = None,
    name: str | None = None,
) -> Buildable | Blocked | Refused:
    """A new Aegis stack's selection checked by the rules ``aegis init``
    enforces: ``components`` and/or ``services`` as ``init`` takes them
    (``"worker[taskiq],database[postgres]"``, ``"auth[org],ai[anthropic,rag]"``),
    or a ``blueprint``, with an optional ``python_version`` and project
    ``name``. It comes back as the ``command`` that builds it and every
    part it makes (``components`` includes what the choices brought), or
    as the ``rules`` it breaks and the components ``missing``. Leave
    ``components`` out and the services bring what they need. Where you
    can draw cards, check every selection, the first and each change
    after it, by drawing it as a stack card instead
    (``draw_card(kind="stack", payload={"title": ..., "components": ...,
    "services": ...})``, the same selection), so they see it come
    together, a refused one too: a part is not in until a card you drew
    shows it (a check you leave undrawn is drawn for you). The card
    carries the command: say what changed, never read the command out.
    Where you cannot draw, show what the selection builds and end on the
    command this check returned, never one you wrote."""
    found = check_given(
        components=components,
        services=services,
        blueprint=blueprint,
        python_version=python_version,
        name=name,
    )
    if found is None:
        return Refused(error=NOTHING_CHOSEN)
    return found


def mapped() -> str:
    """What an agent's map says of it."""
    return (
        "Making a new Aegis stack: stack_menu has every component and service "
        "aegis init offers and the rules between them, stack_part one part "
        "whole, and stack_check checks a selection into the init command "
        "that builds it."
    )


register_tool(
    "stack_menu",
    stack_menu,
    description="Making a new stack: what aegis init offers, in brief",
    effect="read",
    doing="Reading the stack menu",
)
register_tool(
    "stack_part",
    stack_part,
    description="Making a new stack: one part aegis init offers, whole",
    effect="read",
    doing="Reading a part",
)
register_tool(
    "stack_check",
    stack_check,
    description=(
        "Making a new stack: a selection checked into the command that "
        "builds it, or the rules it breaks"
    ),
    effect="read",
    doing="Checking the stack",
)
