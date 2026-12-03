"""The stack a selection builds, drawn under an answer on the map as
Overseer draws one (the ``stack`` card kind).

She passes the selection, as she gives it to ``stack_menu``; never nodes
or lines. The server checks it once, when it is drawn (``prepare``,
``app.services.system.stack_menu``), and keeps what it builds: each part
by its map name, the options chosen for it, whether the selection brought
it (the database under auth, the embeddings server under RAG), and the
command. What every stack is built on (the Server, the frontend) is on
every card. A selection ``aegis init`` refuses draws nothing: its rules
come back as the tool's error."""

from __future__ import annotations

from pydantic import BaseModel

from app.core import ownership
from app.core.stack_menu import flags_given
from app.core.stack_menu.catalog import CORE_COMPONENTS
from app.core.stack_menu.component_utils import (
    extract_base_component_name,
    parse_component_name,
)
from app.core.stack_menu.selection import merged, split_services
from app.services.system import stack_menu
from app.services.system.stack_menu import Blocked


class StackAsk(BaseModel):
    """What she asks for: a title and the selection, as ``stack_menu``
    takes it."""

    title: str
    components: str | None = None  # "worker[taskiq],database[postgres]"
    services: str | None = None  # "auth[org],ai[anthropic,rag]"
    blueprint: str | None = None
    python_version: str | None = None
    name: str | None = None  # the project's


class StackPart(BaseModel):
    key: str  # its name on the map
    options: list[str]
    brought: bool


class StackCard(BaseModel):
    """What is kept: the parts the selection builds, and its command."""

    title: str
    command: str
    parts: list[StackPart]


def _asked(ask: StackAsk) -> set[str]:
    """The parts the selection did not bring: those she named, by flag or
    by the blueprint that stands for them, and what every stack has."""
    flags = flags_given(ask.components, ask.services, ask.blueprint)
    named = (one for flag in flags for one in split_services(flag or ""))
    return {extract_base_component_name(one) for one in named} | set(CORE_COMPONENTS)


def _part(spelled: str, asked: set[str]) -> StackPart:
    """``database[postgres]`` as the part it is on the map."""
    name, chosen = parse_component_name(spelled)
    return StackPart(
        key=ownership.by_cli(name),
        options=split_services(chosen or ""),
        brought=name not in asked,
    )


async def prepare(ask: StackAsk) -> StackCard:
    """``ask`` checked and staged as the parts it builds; ValueError with
    what to fix when there is no selection, or one ``aegis init`` would
    refuse."""
    found = stack_menu.check_given(**ask.model_dump(exclude={"title"}))
    if found is None:
        raise ValueError(
            "no selection to draw: pass components, services or a blueprint, "
            "as you gave them to stack_menu"
        )
    if isinstance(found, Blocked):
        missing = f" Missing: {', '.join(found.missing)}." if found.missing else ""
        raise ValueError(" ".join(found.rules) + missing)
    asked = _asked(ask)
    components = merged(list(found.components), list(CORE_COMPONENTS))
    return StackCard(
        title=ask.title,
        command=found.command,
        parts=[_part(one, asked) for one in (*components, *found.services)],
    )
