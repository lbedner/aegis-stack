"""Cards the assistant draws in a reply: the kinds, and the turn's stage.

Three rules the shape enforces:

**The model authors data, never layout.** A ``kind`` selects a template
the app wrote; no classes, colours or column order travel in a payload.

**A kind owns a schema, checked when the card is drawn.** Rows come out of
a code-mode script, which can produce any shape; a payload that does not
fit is a tool error the assistant can fix on its next step, never a stored
row that fails in a template later.

**The tool runs inside the sandbox.** ``draw_card`` stays inside
``run_code``, so the rows a script just computed go straight into the card
rather than being typed out again. The cards a script draws are staged for
the turn and ride that script's trace entry as markers (``attach_cards``),
which is what the settled message draws from.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, SerializeAsAny, ValidationError
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import steps
from app.core.chat_transcript import DRAW_CARD, DRAWN_CARD, card_markers
from app.core.db import get_async_session
from app.core.figures import FIGURES, absent, misfit, shape_of
from app.core.tools import (
    Refused,
    current_conversation_id,
    load_tools_once,
    register_tool,
)
from app.services.ai.domains.chat import path_card, stack_card
from app.services.ai.domains.chat.chart_cards import (
    ROW_CAP,
    SLICE_CAP,
    TABLE_ROWS,
    BarPayload,
    ComparePayload,
    PiePayload,
    TablePayload,
    TrendPayload,
    in_dollars,
)
from app.services.ai.models.chat_card import ChatCard

MARKER = DRAWN_CARD


@dataclass(frozen=True, slots=True)
class Lookup:
    """The read a kind draws: ``tool``, whose call is drawn as this card
    where the script drew none of its own; ``payload``, that call's
    arguments as the card's; ``said``, what she is told of it. Told to draw
    each check as a card, a local model checked every selection on a call
    and drew none (2026-12-14), and read a case and drew it as a table
    (2026-12-23): a lookup is drawn, whatever the model. ``also``: reads that
    come to this card by what they answered, each with the payload that
    answer makes, or None where it is of no one card."""

    tool: str
    said: str
    payload: Callable[[dict[str, Any]], dict[str, Any]] = dict
    also: Mapping[str, Callable[[Any], dict[str, Any] | None]] = field(
        default_factory=dict
    )

    def asked(self, made: Sequence[tuple[str, dict[str, Any], Any]]) -> Any:
        """The card's payload from a script's calls (name, arguments,
        answer), the last that names one; None where none does."""
        named = [self.payload(args) for name, args, _ in made if name == self.tool]
        led = [self.also[name](answer) for name, _, answer in made if name in self.also]
        return next(reversed(named or [one for one in led if one]), None)


@dataclass(frozen=True, slots=True)
class CardKind:
    """One drawable kind. ``rows`` is its own ceiling (0: nothing to cap):
    a ranking and a two-figure comparison want very different limits. A
    kind the server fills in (``prepare``: a path staged from the request
    she names) keeps what it made, not what she asked: ``stored``, the
    shape a drawn card is kept in and read back through (its schema, for
    the rest). ``lookup``: the read it draws; what it made is what she
    answers from, so drawing it hands it back, one call for both. ``again``:
    what to ask, from a kept card, to draw it as things stand now, for a
    kind whose subject moves while it is up (a case, as its papers are
    approved); the rest stay as drawn."""

    name: str
    schema: type[BaseModel]
    template: str
    rows: int
    stored: type[BaseModel]
    prepare: Callable[[Any], Awaitable[BaseModel]] | None = None
    lookup: Lookup | None = None
    again: Callable[[Any], dict[str, Any]] | None = None


_KINDS: dict[str, CardKind] = {}


def register_kind(
    name: str,
    schema: type[BaseModel],
    *,
    rows: int,
    stored: type[BaseModel] | None = None,
    prepare: Callable[[Any], Awaitable[BaseModel]] | None = None,
    lookup: Lookup | None = None,
    again: Callable[[Any], dict[str, Any]] | None = None,
) -> CardKind:
    """A kind ``draw_card`` offers, drawn by its template. A service adds its
    own from its ``tools.py``, beside the tools it draws from."""
    template = f"partials/chat/cards/{name}.html"
    kind = CardKind(
        name, schema, template, rows, stored or schema, prepare, lookup, again
    )
    _KINDS[name] = kind
    _offer()
    return kind


def kind_names() -> tuple[str, ...]:
    return tuple(sorted(_KINDS))


def lookups() -> list[tuple[str, Lookup]]:
    """Each kind drawn from a read, with that read."""
    return [(name, kind.lookup) for name, kind in _KINDS.items() if kind.lookup]


def lookup(name: str) -> CardKind | None:
    """The kind called ``name``. A process that only draws a kept card never
    built an agent, so the services' own kinds are loaded here first."""
    load_tools_once()
    return _KINDS.get(name)


# A kind with a ``lookup``: she fetched the same case first and drew it as a
# table, or fetched it again (2026-12-23).
LOOKS_UP = (
    "(looks its data up itself and answers with it in 'card': fetch nothing "
    "first, and never draw what it covers as a table)"
)


def kinds_help() -> str:
    """Every kind and its payload, derived from the schemas: a hand-kept
    list is one a new kind silently falls out of."""
    lines = []
    for name in kind_names():
        kind = _KINDS[name]
        cap = f" (max {kind.rows} rows)" if kind.rows else ""
        own = f" {LOOKS_UP}" if kind.lookup else ""
        lines.append(f"- {name}{cap}: {shape_of(kind.schema)}{own}")
    return "\n".join(lines)


def kept(row: ChatCard) -> tuple[CardKind, BaseModel] | None:
    """A stored card's kind and payload, read through the shape the kind
    keeps (its defaults fill in); None for a kind that is gone, or a
    payload an old version kept in another shape."""
    kind = lookup(row.kind)
    if kind is None:
        return None
    try:
        return kind, kind.stored.model_validate(row.payload)
    except ValidationError:
        return None


async def stored_card(card_id: str) -> ChatCard | None:
    """A drawn card by id, read in a session of its own that is closed on
    return: SQLite sessions here BEGIN IMMEDIATE, so a caller holding one
    open while it checks the conversation locked against itself."""
    async with get_async_session() as session:
        return await session.get(ChatCard, card_id)


async def as_it_stands(row: ChatCard) -> BaseModel | None:
    """What ``row`` would show drawn now (``CardKind.again``); None where its
    kind stays as drawn, or its subject is gone."""
    found = kept(row)
    if found is None or found[0].again is None or found[0].prepare is None:
        return None
    kind, card = found
    try:
        return await kind.prepare(kind.schema.model_validate(kind.again(card)))
    except ValueError:
        return None


async def redrawn(session: AsyncSession, card_id: str, now: BaseModel) -> ChatCard:
    """The card ``card_id``, kept from here on as ``now`` (``as_it_stands``)."""
    row = await session.get_one(ChatCard, card_id)
    row.payload = now.model_dump(mode="json")
    session.add(row)
    await session.commit()
    return row


# --- the turn ----------------------------------------------------------------

_staged: ContextVar[list[dict[str, Any]] | None] = ContextVar(
    "drawn_cards", default=None
)


_heard: ContextVar[bool] = ContextVar("cards_heard", default=False)
# Every card this stage has drawn: ``_staged`` is emptied as each is moved.
_ever: ContextVar[list[str] | None] = ContextVar("cards_ever", default=None)

# What is said beside a card on a turn that is heard (a call): the card's
# own answer there, the last thing she reads before she speaks, and a line
# of the call's rules (``live_engines``), for the script that prints only
# its id. One text in code; the call's rules are kept in each engine's
# row, so a reword here goes to those rows like any change to the rules.
SAY = (
    "With a card up they are looking at it: say the one thing it means, and "
    'none of its figures or rows ("one is far ahead and the rest sit close '
    'together", never "the first has three hundred and twelve, the second '
    'one hundred and forty").'
)


@contextmanager
def card_stage(heard: bool = False) -> Iterator[list[dict[str, Any]]]:
    """The turn wrapper: ``draw_card`` stages a marker per card here, and
    the stream moves them onto the script that drew them. ``heard``: the
    turn is said aloud to someone who sees its cards, so a card drawn in it
    answers what to say beside it (``SAY``)."""
    drawn: list[dict[str, Any]] = []
    token, was, ever = _staged.set(drawn), _heard.set(heard), _ever.set([])
    try:
        yield drawn
    finally:
        _staged.reset(token)
        _heard.reset(was)
        _ever.reset(ever)


def staged(card_id: str) -> None:
    """A card drawn on this stage, to be moved onto its script."""
    if (now := _staged.get()) is not None and (ever := _ever.get()) is not None:
        now.append({"kind": MARKER, "id": card_id})
        ever.append(card_id)


def on_stage() -> bool:
    """Whether this turn has somewhere to put a card."""
    return _staged.get() is not None


def up() -> int | None:
    """How many cards this stage has drawn; None where no one sees them."""
    return len(_ever.get() or ()) if _heard.get() else None


# Said with the result of a script that drew no card on a heard turn
# (2026-12-20): a reminder of the call's rule (``live_engines``), not one.
UNDRAWN = (
    "This script drew no card. If your answer needs none, or one is up, answer "
    "now. If it needs one, draw it from the variables this script set, which "
    "are still here: fetch nothing again."
)


def drew() -> bool:
    """Whether the script just run left a card on the stage (a finished
    script's cards are moved off it: ``attach_cards``)."""
    return bool(_staged.get())


def undrawn() -> str | None:
    """``UNDRAWN`` when the turn is heard and the script just run drew no
    card, else None."""
    return UNDRAWN if _heard.get() and not drew() else None


def attach_cards(entry: dict[str, Any], drawn: list[dict[str, Any]]) -> None:
    """Move the cards drawn so far onto the trace entry that just finished
    (``record_tool_result``'s: the ``run_code`` that drew them), emptying
    ``drawn``."""
    if not drawn:
        return
    entry["component"] = [*card_markers(entry), *drawn]
    drawn.clear()


class Drawn(BaseModel):
    """A card drawn under the answer; what it holds too, for a kind whose
    card is the answer (``CardKind.told``)."""

    model_config = FIGURES

    kind: str
    id: str
    card: SerializeAsAny[BaseModel] | None = absent()
    say: str | None = absent()  # on a call: what to say beside it


async def draw_card(kind: str, payload: dict[str, Any]) -> Drawn | Refused:
    """Draw a card under your answer. The figures your answer rests on go
    in one, asked or not: a table or a list of figures typed into your
    answer is not a card. Asked for a kind (a table, a pie), draw that
    kind. Otherwise the numbers choose for you, whatever the subject:
        two figures to hold against each other -> compare
        one measure across many dates -> trend
        three or more, ranked -> bar
        parts of a whole -> pie, every part given: past eight the
          smallest are drawn as one, Everything else
        rows each carrying several values -> table
        one figure, or none -> no card, just say it
        a flow on the map -> path: a request's replay (request_id), a
          route's code path (route: what its code can do, never run;
          also what a route touches, what happens when someone signs
          up, pays, uploads: its route) or,
          for a flow neither shows, its stops (node ids from ontology, in
          order: the server joins them along the map's own lines and
          refuses a stop none reaches)
        how a part or a table is wired, what it connects to, what uses
          it, what breaks if it fails -> path with its node (its id, a
          table's object:<name> too: what the ontology joins it to, on
          the map; an outside system's function:<name>, app:<name> or
          table:<schema.name> too: who calls it and what it calls or
          links to, the first few a side)
        what is inside a service, how it is built, its pieces -> path
          with inside (its id, service:ai): its pieces lane by lane, the
          ways in, wiring, facade, domains, data and what it reaches
        a new Aegis stack someone is putting together -> stack: the
          selection as stack_check takes it (components, services or a
          blueprint), drawn as the parts it builds and its command, or
          a refused one's rule. Drawing it checks it: draw it in place of
          a stack_check
        call these a flow, a replay, a code path or its wiring, never a
          "path card"; a diagram of parts is this card, never arrows
          typed in your answer. Name its parts as the map titles them
          (Server, Authentication, Cache): each one you name lights on
          the card as it is read or heard

    Compute the data first, then call this with the kind and the data -
    it displays what you give it and computes nothing itself. In code
    mode it ends the script that computed the data, its kind picked in
    code from those rows, never in a later run and never skipped for not
    having seen them, and its answer printed (it says the card is up, or
    what to fix):
        rows = [{"label": k, "value": v} for k, v in counts.items()]
        if len(rows) >= 3:
            card = {"title": "Errors", "measure": "Count", "unit": "count", "rows": rows}
            drawn = await draw_card(kind="bar", payload=card)
            print(drawn)

    Pass data only: layout and colours belong to the kind. A unit is "money"
    (integer cents), "percent" (0 to 100: "86.1" for 86.1%) or "count";
    leave it out for the app's default.
    Keep a card within its kind's rows (below). One card per answer:
    drawing again replaces the one before, so fix a card by redrawing it.

    Answers its 'kind' and 'id' (a kind that looks its data up itself, a
    stack, its 'card' too: what it found, to answer from; on a call 'say': what to say
    beside it), or an 'error' saying what to fix. An error drew
    nothing: fix what it says and call again before you answer, never
    answer as if the card were there.

    Kinds, and the payload each takes:
    """
    conversation_id = current_conversation_id.get()
    if not on_stage() or not conversation_id:
        return Refused(error="No conversation turn is active; nothing was drawn.")
    declared = lookup((kind or "").strip())
    if declared is None:
        offered = ", ".join(kind_names())
        return Refused(error=f"Unknown card kind {kind!r}. Available kinds: {offered}.")
    try:
        data = declared.schema.model_validate(payload)
    except ValidationError as exc:
        return Refused(error=f"{declared.name} card: {misfit(exc, declared.schema)}")
    if in_dollars(payload, data):
        return Refused(
            error=f"{declared.name} card: money is whole cents, and these "
            "have a fraction. Pass each *_cents figure as it came, never divided "
            "by 100, and round() one you worked out from them."
        )
    held = len(getattr(data, "rows", None) or [])
    if declared.rows and not held:
        return Refused(
            error=f"{declared.name} card has no rows. Draw it from what "
            "the lookup returned, in the same script, after it returns."
        )
    if declared.rows and held > declared.rows:
        return Refused(
            error=f"{declared.name} card takes at most {declared.rows} rows, "
            f"got {held}. Narrow it and say the rest in prose."
        )
    if declared.prepare is not None:
        try:
            data = await declared.prepare(data)
        except ValueError as exc:
            return Refused(error=f"{declared.name} card: {exc}")
    async with get_async_session() as session:
        card = keep(
            session, conversation_id, declared.name, data.model_dump(mode="json")
        )
    told = data if declared.lookup else None
    return put_up(declared.name, card.id, told)


def keep(
    session: AsyncSession, conversation_id: str, kind: str, payload: dict[str, Any]
) -> ChatCard:
    """A card added to its conversation, under an id of its own."""
    card = ChatCard(conversation_id=conversation_id, kind=kind, payload=payload)
    session.add(card)
    return card


def put_up(kind: str, card_id: str, told: stack_card.StackCard | None = None) -> Drawn:
    """A kept card under this answer (and, on a call, up for who is on
    it)."""
    staged(card_id)
    steps.drew(card_id)
    say = SAY if _heard.get() else None
    return Drawn(kind=kind, id=card_id, card=told, say=say)


_ABOUT = draw_card.__doc__ or ""


def _offer() -> None:
    """``draw_card`` with every kind there is in its description, which the
    model reads: registered again as each kind joins, before an agent is
    built from it."""
    draw_card.__doc__ = _ABOUT + kinds_help()
    register_tool(
        DRAW_CARD,
        draw_card,
        description="Draw a chart, ranking, comparison or table under the answer",
        # It shows what a script computed and changes nothing.
        effect="read",
        replace=True,
        doing="Drawing it",
    )


register_kind("table", TablePayload, rows=TABLE_ROWS)
register_kind("bar", BarPayload, rows=ROW_CAP)
register_kind("pie", PiePayload, rows=SLICE_CAP)
register_kind("compare", ComparePayload, rows=0)
register_kind("trend", TrendPayload, rows=400)
register_kind(
    "path",
    path_card.PathAsk,
    rows=0,
    stored=path_card.PathCard,
    prepare=path_card.prepare,
)
register_kind(
    "stack",
    stack_card.StackAsk,
    rows=0,
    stored=stack_card.StackCard,
    prepare=stack_card.prepare,
    lookup=Lookup(
        "stack_check",
        "This selection is drawn on a stack card, which carries its command: "
        "say what changed, never the command.",
        stack_card.from_check,
    ),
)
