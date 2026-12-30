"""What each part holds, as figures (``app.core.aggregates``): declared by
each part beside its data, found by its module's name, read through the
shared cache, over one of the app's windows."""

from contextlib import nullcontext
from datetime import datetime
import types
import typing

from pydantic import BaseModel
import pytest

from app.core import aggregates, discovery, ranges
from app.core.aggregates import Aggregate
from app.core.cache import CacheService
from app.core.figures import FIGURES


class Runs(BaseModel):
    model_config = FIGURES

    total: int


class Reads(list[tuple[object, int | None]]):
    """An aggregate's read: each ask's session and window, kept."""

    async def __call__(self, session: object, days: int | None) -> Runs:
        self.append((session, days))
        return Runs(total=3)


def _declares(monkeypatch: pytest.MonkeyPatch, part: str, *declared: Aggregate) -> None:
    """``part`` is the app's one part, with these aggregates (or none said)."""
    said = {"AGGREGATES": declared} if declared else {}
    module = types.SimpleNamespace(__name__=f"app.services.{part}.aggregates", **said)
    monkeypatch.setattr(discovery, "import_modules_named", lambda *_: [module])


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> Reads:
    """The scheduler's job runs, declared; the reads made of them."""
    found = Reads()
    _declares(monkeypatch, "scheduler", Aggregate("runs", "Job runs", found))
    cache = CacheService()
    monkeypatch.setattr(aggregates, "get_cache", lambda: cache)
    monkeypatch.setattr(aggregates, "_session", nullcontext)
    return found


def test_each_parts_aggregates_are_named_after_their_part(
    asked: Reads,
) -> None:
    assert list(aggregates.declared()) == ["scheduler.runs"]


@pytest.mark.parametrize(
    ("declared", "said"),
    [
        # Not a silent winner: the second would hide the first.
        ([Aggregate("runs", "", Reads()) for _ in range(2)], "scheduler.runs"),
        ([], "declares no AGGREGATES"),
    ],
)
def test_a_name_claimed_twice_or_a_module_declaring_none_is_an_error(
    monkeypatch: pytest.MonkeyPatch, declared: list[Aggregate], said: str
) -> None:
    _declares(monkeypatch, "scheduler", *declared)

    with pytest.raises(ValueError, match=said):
        aggregates.declared()


async def test_two_asks_within_a_minute_read_once(asked: Reads) -> None:
    """A burst of questions costs one query."""
    first = await aggregates.read("scheduler.runs", 7)
    again = await aggregates.read("scheduler.runs", 7)

    assert first == again == Runs(total=3)
    assert [days for _, days in asked] == [7]


async def test_a_window_is_one_of_the_apps(asked: Reads) -> None:
    """The range chips' days, never their ``ALL`` stand-in; ``ALL``, or
    none, is all of it."""
    with pytest.raises(ValueError, match=r"1, 7, 14, 30, 90, 365, or none") as said:
        await aggregates.read("scheduler.runs", 5)
    assert str(ranges.ALL) not in str(said.value)

    await aggregates.read("scheduler.runs", ranges.ALL)
    await aggregates.read("scheduler.runs")

    assert [days for _, days in asked] == [None]  # the same window: read once


async def test_an_unknown_aggregate_names_the_known_ones(
    asked: Reads,
) -> None:
    with pytest.raises(ValueError, match="scheduler.runs"):
        await aggregates.read("scheduler.run", 7)


async def test_one_kept_outside_the_database_opens_no_session(
    asked: Reads, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A part whose data lives elsewhere (RAG's vector store) reads on a
    stack with no database."""

    def no_database() -> None:
        raise AssertionError("a session was opened")

    held = Aggregate("collections", "", asked, database=False)
    _declares(monkeypatch, "rag", held)
    monkeypatch.setattr(aggregates, "_session", no_database)

    await aggregates.read("rag.collections")

    assert asked == [(None, None)]


async def test_one_with_no_dates_reads_once_for_every_window(
    asked: Reads, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its figures are all of it whatever window is asked: one query, one
    cached answer."""
    undated = Aggregate("collections", "", asked, database=False, dated=False)
    _declares(monkeypatch, "rag", undated)

    await aggregates.read("rag.collections", 7)
    await aggregates.read("rag.collections", 30)

    assert [days for _, days in asked] == [None]


def test_grouped_rows_tally_by_each_label() -> None:
    """One grouped read, ``(status, kind, n)``, gives each label's counts,
    summed over the others; none read is every label empty."""
    rows = [("pending", "note", 2), ("rejected", "note", 1), ("pending", "tag", 4)]

    assert aggregates.tally(rows, 2) == [
        {"pending": 6, "rejected": 1},
        {"note": 3, "tag": 4},
    ]
    assert aggregates.tally([], 2) == [{}, {}]


def test_every_aggregate_this_app_declares_is_figures() -> None:
    """Never a row: each read returns a frozen model refusing what it does
    not declare, whose fields are figures and the labels they are grouped
    by, or a record of those by a label (one outside system's figures by
    its name); never a list of rows."""
    for name, one in aggregates.declared().items():
        assert _record(one.figures), name


def test_a_record_of_rows_is_not_figures() -> None:
    """The record a summary may hold is held to the summary's own rule."""

    class Rows(BaseModel):
        model_config = FIGURES
        rows: list[str]

    class Holds(BaseModel):
        model_config = FIGURES
        by_system: dict[str, Rows]

    class Loose(BaseModel):
        total: int

    assert not _record(Holds)
    assert not _record(Loose)  # not frozen: a figure never changes once read


def _record(model: type[BaseModel]) -> bool:
    """Frozen, refusing what it does not declare, every field figures."""
    config = model.model_config
    return (
        config.get("frozen") is True
        and config.get("extra") == "forbid"
        and all(_figures(f.annotation) for f in model.model_fields.values())
    )


def _figures(annotation: object) -> bool:
    """A scalar, a timestamp, a mapping of labels to figures, or a record
    of them."""
    origin, args = typing.get_origin(annotation), typing.get_args(annotation)
    if origin is typing.Annotated:
        return _figures(args[0])
    if origin is dict:
        return args[0] is str and _figures(args[1])
    if origin in (types.UnionType, typing.Union):
        return all(_figures(arg) for arg in args)
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return _record(annotation)
    return annotation in (int, float, str, bool, datetime, type(None))
