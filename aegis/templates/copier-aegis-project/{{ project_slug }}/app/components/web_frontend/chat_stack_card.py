"""A stack card's map (``stack_card``): the parts a selection builds,
placed as Overseer's map places a stack (``overseer_map.layout`` over
``topology.shape``), from what the card kept. No part here is running, so
none has a state: a node says its options and whether the selection
brought it; what runs in the Server is its chips, as on the map, but
for its services: each its own small card under it (``apart``), wired
to what it needs, so a service is a part to point at."""

from typing import Any

from app.core.ontology.parts import INSIDE, PARTS
from app.core.ownership import HOST, TAKES, by_cli
from app.core.stack_menu.catalog import SERVICES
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
        "small": key in SERVICES,
    }


def apart(found: topology.Shape) -> topology.Shape:
    """``found`` with its services out of the Server: a tier under it,
    each wired from it and to the parts it needs that the stack has."""
    services = [key for key in found.hosted if key in SERVICES]
    if not services:
        return found
    tiers = found.tiers
    at = next(i for i, tier in enumerate(tiers) if HOST in tier) + 1
    placed = {key for tier in tiers for key in tier}
    needs = [
        (key, by_cli(need))
        for key in services
        for need in SERVICES[key].requires
        if by_cli(need) in placed and by_cli(need) != HOST
    ]
    return topology.Shape(
        tiers=[*tiers[:at], services, *tiers[at:]],
        links=[*found.links, *((HOST, key) for key in services), *needs],
        hosted=[key for key in found.hosted if key not in services],
    )


def drawn(card: StackCard) -> dict[str, Any]:
    """What ``stack.html`` draws: the card's parts on the map, and what
    lives inside one of them and is drawn apart (the queue, in the cache),
    where a part there takes from it (the worker), as on Overseer's map."""
    items = [_item(part.key, part.options, part.brought) for part in card.parts]
    taken = {TAKES.get(part.key) for part in card.parts}
    items += [_item(key, [], False) for key in INSIDE if key in taken]
    found = apart(topology.shape([item["key"] for item in items]))
    view = overseer_map.layout(items, found) | {"map_natural": True}
    return {"stack_map": overseer_map.drawn(view)}
