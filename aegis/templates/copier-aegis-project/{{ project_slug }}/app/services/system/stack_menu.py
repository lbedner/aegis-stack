"""The ``stack_menu`` tool: composing a new stack by the rules ``aegis
init`` enforces (``app.core.stack_menu``, the generator's own check), and
the line naming it in an agent's map (``mapped``). The menu in brief, one
part whole, or a selection checked into its command; the CLI
(``stack-menu``) and the API (``/api/v1/stack-menu``) answer with the
same."""

from pydantic import BaseModel

from app.core.figures import FIGURES, absent
from app.core.stack_menu import (
    MENU,
    SelectionError,
    build_replay_command,
    checked_selection,
)
from app.core.tools import register_tool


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
    "memory. Check the selection after each change, show what it now "
    "builds, and end on the command the check returned. You write the "
    "selection: never ask them to spell bracket syntax. Where you can "
    "draw cards, check by drawing the selection as a stack card, so they "
    "see it come together, a refused one too, with the rule and what "
    "would fix it. When a check "
    "names missing components, offer both fixes: add them, or leave "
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


async def stack_menu(
    part: str | None = None,
    components: str | None = None,
    services: str | None = None,
    blueprint: str | None = None,
    python_version: str | None = None,
    name: str | None = None,
) -> Menu | Part | Buildable | Blocked:
    """Composing a new Aegis stack, by the rules ``aegis init`` enforces.
    No arguments: the menu in brief (each component and service with the
    names of its options, the blueprints, the Python versions, and the
    rules between parts: what ``init`` refuses and what a choice brings,
    each with an example). ``part`` (``ai``): it whole, every option with
    its choices and default. ``components`` and/or ``services`` as
    ``init`` takes them (``"worker[taskiq],database[postgres]"``,
    ``"auth[org],ai[anthropic,rag]"``), or a ``blueprint``, with an
    optional ``python_version`` and project ``name``: the selection
    checked. It comes back as the ``command`` that builds it and every
    part it makes (``components`` includes what the choices brought), or
    as the ``rules`` it breaks and the components ``missing``. Leave
    ``components`` out and the services bring what they need. The command
    is only ever a check's (this tool's, or a drawn stack card's): give
    that back, never write one."""
    found = check_given(
        components=components,
        services=services,
        blueprint=blueprint,
        python_version=python_version,
        name=name,
    )
    if found is not None:
        return found
    return part_named(part) if part else menu()


def mapped() -> str:
    """What an agent's map says of it."""
    return (
        "Making a new Aegis stack: the stack_menu tool has every component "
        "and service aegis init offers, their options and the rules between "
        "them, and checks a selection into the init command that builds it."
    )


register_tool(
    "stack_menu",
    stack_menu,
    description=(
        "Making a new stack: what aegis init offers, and a selection checked "
        "into the command that builds it"
    ),
    effect="read",
    doing="Checking the stack menu",
)
