"""A flow on the map, drawn under an answer and played as Overseer's
replay plays it (the ``path`` card kind).

She names its source, never its layout: a kept request (``request_id``,
as ``requests`` lists them: its replay), a route (``route``: its code
path, every hop its code can take, read without running it), a flow's
stops (``stops``, model node ids, joined along the lines the running
model declares) or a node (``node``: its wiring, the edges the ontology
answers for it on the map, drawn when the card is) or a service's
insides (``inside``: its pieces in their lanes, as the map opens it up,
drawn when the card is). Every hop is the
app's own, run, read or declared; none is guessed. The server stages
it once, when it is drawn (``prepare``), into the hops a replay plays
(``RequestHops``), so the card plays after the request is no longer
kept. A request's path is the app's code and traffic: an admin's to
draw."""

from __future__ import annotations

from pydantic import BaseModel, model_validator

from app.core.ontology.observed import running
from app.services.shared.deps import caller_is_admin
from app.services.system import kept_requests, service_pieces, staged_paths
from app.services.system.kept_requests import RequestHops

# The narrowest ask first: of several named, the first usable is drawn.
SOURCES = ("request_id", "route", "node", "inside", "stops")


class PathAsk(BaseModel):
    """What she asks for: a title and a source; of several, the first
    usable in ``SOURCES``' order, the rest dropped."""

    title: str
    request_id: str | None = None  # a kept request's ``id``
    route: str | None = None  # "GET /api/v1/...": its code path
    stops: list[str] | None = None  # node ids in order, at least two
    node: str | None = None  # a node id: its wiring
    inside: str | None = None  # a service's id: its pieces, lane by lane

    @model_validator(mode="after")
    def _one_source(self) -> PathAsk:
        given = [n for n in SOURCES if getattr(self, n)]  # "" and [] name nothing
        if not given:
            raise ValueError(
                "name one of request_id (a kept request: its replay), route "
                "('METHOD /path': its code path, drawn for you), stops (two "
                "or more node ids such as service:auth, for a flow no request "
                "or route shows), node (one node id: how it is wired) or "
                "inside (a service id such as service:ai: what is inside it); got none"
            )
        usable = [n for n in given if n != "stops" or len(self.stops or []) > 1]
        if not usable:
            raise ValueError("stops: a flow goes from one part to another; name two")
        for dropped in set(SOURCES) - {usable[0]}:
            setattr(self, dropped, None)
        return self


class PathCard(BaseModel):
    """What is kept: the path as hops (a request's as it ran, or staged),
    the node whose wiring it draws, or the service whose insides it does."""

    title: str
    path: RequestHops | None = None
    node: str | None = None
    inside: str | None = None


async def prepare(ask: PathAsk) -> PathCard:
    """``ask`` staged as the hops a replay plays; ValueError saying what to
    fix when it cannot be."""
    if not await caller_is_admin():
        raise ValueError("A request's path is the app's code: an admin's to draw.")
    if ask.request_id is not None:
        found = await kept_requests.find(ask.request_id)
        if found is None:
            raise ValueError(
                f"Request {ask.request_id!r} is no longer kept; "
                "the requests tool lists the ones that are."
            )
        return PathCard(title=ask.title, path=found)
    if ask.node is not None:
        model = await running()
        if (found := staged_paths.around(model, ask.node)) is None:
            if not staged_paths.wired(model, ask.node):
                raise ValueError(
                    f"Nothing on the map: no line joins {ask.node} to anything "
                    "the map draws. Draw a part it is wired to (its owner, a "
                    "queue, a service), or say it in words."
                )
        elif not (found[1] or found[2]):
            raise ValueError(
                f"Nothing else calls {ask.node} or links to it, and it points "
                "at nothing else: there is no wiring to draw. Say that in words."
            )
        return PathCard(title=ask.title, node=ask.node)
    if ask.inside is not None:
        if not service_pieces.held(ask.inside):
            raise ValueError(
                f"{ask.inside} does not open up: only a service with pieces of "
                "its own has insides to draw. Draw its wiring (node) instead."
            )
        return PathCard(title=ask.title, inside=ask.inside)
    if ask.route is not None:
        staged = await staged_paths.route(ask.route)
    else:
        staged = staged_paths.joined(await running(), ask.stops or [])
    return PathCard(title=ask.title, path=staged)
