"""A stack card's map (``stack_card``): the parts a selection builds,
placed as Overseer's map places a stack (``overseer_map.layout`` over
``topology.shape``), from what the card kept. No part here is running, so
none has a state: a node says its options and whether the selection
brought it; what runs in the Server is its chips, as on the map."""

from typing import Any

from app.core.ontology.parts import INSIDE, PARTS
from app.core.ownership import TAKES
from app.services.ai.service import StackCard
from app.services.system import topology
from app.services.system.ui import get_component_title, registry_key

from . import overseer_map

BROUGHT = "brought"


def _title(key: str) -> str:
    """A part as Overseer names it (the Server, the Cache), in any stack;
    the queue, no part of its own, by its key."""
    part = PARTS.get(key)
    group = f"{part.kind}s" if part else "components"
    return get_component_title(registry_key(group, key))


def _item(key: str, options: list[str], brought: bool) -> dict[str, Any]:
    """A part as the map's node (or the Server's chip) for it."""
    chosen = ", ".join(options)
    mark = BROUGHT if brought else ""
    return {
        "key": key,
        "title": _title(key),
        "tone": "",
        "url": "",
        "place": "stack",
        "role": topology.ROLES.get(key),
        "message": chosen,
        "note": mark,
        "load": " - ".join(filter(None, (chosen, mark))),
    }


def drawn(card: StackCard) -> dict[str, Any]:
    """What ``stack.html`` draws: the card's parts on the map, and what
    lives inside one of them and is drawn apart (the queue, in the cache),
    where a part there takes from it (the worker), as on Overseer's map."""
    items = [_item(part.key, part.options, part.brought) for part in card.parts]
    taken = {TAKES.get(part.key) for part in card.parts}
    items += [_item(key, [], False) for key in INSIDE if key in taken]
    view = overseer_map.layout(items) | {"map_natural": True}
    return {"stack_map": overseer_map.drawn(view)}
