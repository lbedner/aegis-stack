"""The research service (#1422): outside posts and threads, collected by
saved searches (watches) into one store, whatever the source.

A source is a plugin's business: it searches, reads a thread, refreshes
numbers. Everything else is here, tested through a fake source.
"""

from dataclasses import replace
from datetime import date, datetime
from typing import Any

import pytest
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.tools import result_data
from app.services.research.domains.sources import registry
from app.services.research.domains.watches.refresh import refresh_every_watch
from app.services.research.models import ResearchItem, ResearchItemSnapshot
from app.services.research.service import (
    ResearchService,
    SourceFailedError,
    WatchNotFoundError,
)
from tests._research import FakeSite, comment, story
from tests._session import opens

# Most tests refresh a watch twice to see what changes between runs, so the
# same reads repeat by construction. The nightly pass, the one that must not
# grow with the number of watches, runs under the strict gate below.
pytestmark = pytest.mark.queryspy(allow_n_plus_one=True)


@pytest.fixture
def svc(async_db_session: AsyncSession) -> ResearchService:
    """Nobody's: with no owner, every watch is read."""
    return ResearchService(async_db_session, owner_user_id=None)


async def _watch(svc: ResearchService, q: str, with_threads: bool = False) -> int:
    """A saved search for ``q`` on the fake source: its id."""
    watch = await svc.add_watch("fake", f"All of {q}", {"q": q}, with_threads)
    assert watch.id is not None
    return watch.id


async def _a_reply_vanishes(svc: ResearchService, site: FakeSite) -> None:
    """A thread read twice, its last comment gone the second time."""
    watch = await _watch(svc, "t", with_threads=True)
    site.results["t"] = [story("1", "Launch")]
    nice, agreed = comment("2", "1", "Nice."), comment("3", "2", "Agreed.")
    for replies in ([nice, agreed], [nice]):
        site.threads["1"] = [story("1", "Launch"), *replies]
        await svc.refresh_watch(watch)


async def _items(session: AsyncSession) -> dict[str, ResearchItem]:
    rows = (await session.exec(select(ResearchItem))).all()
    return {row.external_id: row for row in rows}


async def _id(svc: ResearchService, external_id: str) -> int:
    item = (await _items(svc.db))[external_id]
    assert item.id is not None
    return item.id


async def test_an_items_extras_are_the_sources_to_check(
    svc: ResearchService, site: FakeSite
) -> None:
    watch = await _watch(svc, "x")
    site.results["x"] = [story("1", "One", nonsense=True)]

    with pytest.raises(SourceFailedError):
        await svc.refresh_watch(watch)
    assert await _items(svc.db) == {}


async def test_an_item_that_stops_matching_stays_a_past_find(
    svc: ResearchService, site: FakeSite
) -> None:
    watch = await _watch(svc, "t")
    site.results["t"] = [story("1", "Old"), story("2", "Both")]
    await svc.refresh_watch(watch)
    site.results["t"] = [story("2", "Both"), story("3", "New")]
    await svc.refresh_watch(watch)

    every = {item.external_id for item in await svc.search(watch_id=watch)}
    current = {
        item.external_id for item in await svc.search(watch_id=watch, current_only=True)
    }

    assert every == {"1", "2", "3"}
    assert current == {"2", "3"}


async def test_a_thread_comes_back_whole_and_a_vanished_comment_is_marked(
    svc: ResearchService, site: FakeSite
) -> None:
    await _a_reply_vanishes(svc, site)

    found = await svc.thread(await _id(svc, "1"))

    thread = {item.external_id: item for item in found}
    assert set(thread) == {"1", "2", "3"}
    assert thread["3"].parent_id == thread["2"].id
    assert thread["3"].deleted_at is not None and thread["3"].text is None
    assert thread["2"].deleted_at is None


async def test_the_items_aggregate_counts_live_finds_by_source_and_kind(
    svc: ResearchService, site: FakeSite
) -> None:
    """``research.items``: every owner's live finds, fetched in the window,
    by source and by kind; never a title or a query."""
    from datetime import timedelta

    from app.core.time import utcnow
    from app.services.research import aggregates

    await _a_reply_vanishes(svc, site)
    (await _items(svc.db))["2"].fetched_at = utcnow() - timedelta(days=60)
    await svc.db.commit()

    week = await aggregates.items(svc.db, 7)
    ever = await aggregates.items(svc.db, None)

    assert week.by_source == {"fake": 1}
    assert week.by_kind == {"story": 1}
    assert ever.by_kind == {"story": 1, "comment": 1}
    assert "All of" not in ever.model_dump_json()


async def test_the_health_checks_counts_are_a_model(
    svc: ResearchService, site: FakeSite
) -> None:
    """Every owner's watches and items, and the last run, typed."""
    from app.services.research.models import ResearchCounts
    from app.services.research.queries import research_counts

    watch = await _watch(svc, "t")
    site.results["t"] = [story("1", "Launch")]
    await svc.refresh_watch(watch)

    counts = await research_counts(svc.db)

    assert isinstance(counts, ResearchCounts)
    assert (counts.watches, counts.items) == (1, 1)
    assert counts.last_refresh is not None


async def test_one_owner_never_sees_anothers_watches_or_their_finds(
    async_db_session: AsyncSession, site: FakeSite
) -> None:
    mine = ResearchService(async_db_session, owner_user_id=1)
    theirs = ResearchService(async_db_session, owner_user_id=2)
    watch = await _watch(theirs, "t")
    site.results["t"] = [story("1", "Their find")]
    await theirs.refresh_watch(watch)

    assert await mine.list_watches() == []
    assert await mine.search("find") == []
    with pytest.raises(WatchNotFoundError):
        await mine.refresh_watch(watch)
    root = await _id(theirs, "1")
    assert await mine.thread(root) == []
    assert await mine.history(root) == []
    assert len(await theirs.history(root)) == 1


async def test_one_failing_watch_does_not_stop_the_others(
    svc: ResearchService, site: FakeSite
) -> None:
    """A source is a network call; one that times out skips its watch for
    this run, and every other watch still refreshes."""
    broken = await _watch(svc, "boom")
    fine = await _watch(svc, "ok")
    site.results["ok"] = [story("1", "Fine")]
    site.failing.add("boom")

    found = await refresh_every_watch(svc.db)

    assert found == {fine: 1}
    assert set(await _items(svc.db)) == {"1"}
    assert (await svc.get_watch(broken)).refreshed_at is None


async def test_a_thread_that_cannot_be_read_is_skipped_not_the_watch(
    svc: ResearchService, site: FakeSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A source can lack one story's thread (deleted, not indexed yet): that
    thread is skipped and the watch's other finds still save. Read as empty
    instead, it would mark the comments already stored under it deleted."""
    watch = await _watch(svc, "l", with_threads=True)
    site.results["l"] = [story("1", "Gone"), story("3", "Fine")]
    site.threads["1"] = [story("1", "Gone"), comment("2", "1", "Kept from before")]
    site.threads["3"] = [story("3", "Fine"), comment("4", "3", "Nice.")]
    await svc.refresh_watch(watch)
    read = site.thread

    async def lacks_one(external_id: str) -> list[Any]:
        if external_id == "1":
            raise LookupError("404 for item 1")
        return await read(external_id)

    registry.register_source(replace(registry.source_for("fake"), thread=lacks_one))

    found = await svc.refresh_watch(watch)

    items = await _items(svc.db)
    assert found == 2
    assert items["2"].deleted_at is None and items["2"].text == "Kept from before"
    assert items["4"].text == "Nice."


async def test_a_reply_found_by_search_reads_its_whole_thread(
    svc: ResearchService, site: FakeSite
) -> None:
    """A search can hit a comment; with threads, its thread is read from
    the top, and the comment sits under that top."""
    watch = await _watch(svc, "r", with_threads=True)
    hit = comment("2", "1", "A template, nice.")
    hit.root_external_id = "1"
    site.results["r"] = [hit]
    site.threads["1"] = [story("1", "Launch"), comment("2", "1", "A template, nice.")]
    await svc.refresh_watch(watch)

    thread = await svc.thread(await _id(svc, "2"))

    assert [item.external_id for item in thread] == ["1", "2"]


async def test_replies_are_read_through_a_watch_that_reads_threads(
    async_db_session: AsyncSession, site: FakeSite
) -> None:
    """Owner 1 found the story without threads; owner 2's watch read its
    thread. Owner 1 sees the story, not the replies owner 2 collected."""
    site.results["t"] = [story("1", "Launch")]
    site.threads["1"] = [story("1", "Launch"), comment("2", "1", "Nice.")]
    mine = ResearchService(async_db_session, owner_user_id=1)
    theirs = ResearchService(async_db_session, owner_user_id=2)
    await _watch(mine, "t")
    await _watch(theirs, "t", with_threads=True)
    await refresh_every_watch(async_db_session)

    assert {i.external_id for i in await mine.search()} == {"1"}
    assert {i.external_id for i in await theirs.search()} == {"1", "2"}


async def test_deleting_a_watch_drops_what_only_it_found(
    svc: ResearchService, site: FakeSite
) -> None:
    gone = await _watch(svc, "a", with_threads=True)
    kept = await _watch(svc, "b")
    site.results = {
        "a": [story("1", "Only A"), story("3", "Both")],
        "b": [story("3", "Both")],
    }
    site.threads["1"] = [story("1", "Only A"), comment("2", "1", "Reply")]
    await refresh_every_watch(svc.db)
    both = await _id(svc, "3")

    await svc.delete_watch(gone)

    assert set(await _items(svc.db)) == {"3"}
    assert [w.id for w in await svc.list_watches()] == [kept]
    snapshots = (await svc.db.exec(select(ResearchItemSnapshot))).all()
    assert [s.item_id for s in snapshots] == [both]


async def test_a_watch_on_an_uninstalled_source_sits_out(
    svc: ResearchService, site: FakeSite
) -> None:
    """A plugin removed while its watches remain: those watches skip the
    run, and every other watch still refreshes."""
    from app.services.research.models import ResearchWatch

    svc.db.add(ResearchWatch(source="gone", name="Orphan", query={}))
    fine = await _watch(svc, "ok")
    site.results["ok"] = [story("1", "Fine")]

    assert await refresh_every_watch(svc.db) == {fine: 1}


def _on(monkeypatch: pytest.MonkeyPatch, day: int, hour: int = 3) -> None:
    """Refreshes run on September ``day``, 2026, at ``hour`` UTC."""
    from app.services.research.domains.watches import refresh

    monkeypatch.setattr(refresh, "utcnow", lambda: datetime(2026, 9, day, hour))


@pytest.mark.parametrize(
    ("runs", "kept"),
    [
        # A day apiece: each day keeps its own numbers.
        ([(1, 3, 12), (2, 3, 90), (4, 3, 140)], [(1, 12), (2, 90), (4, 140)]),
        # Twice in one day: the later run replaces the day's.
        ([(1, 3, 12), (1, 15, 30)], [(1, 30)]),
    ],
)
async def test_the_row_holds_the_latest_numbers_and_the_history_each_days(
    svc: ResearchService,
    site: FakeSite,
    monkeypatch: pytest.MonkeyPatch,
    runs: list[tuple[int, int, int]],
    kept: list[tuple[int, int]],
) -> None:
    """So when a thread took off is still there after it settles."""
    watch = await _watch(svc, "t")
    for day, hour, score in runs:
        _on(monkeypatch, day, hour)
        site.results["t"] = [story("1", "Show: a template", score=score)]
        await svc.refresh_watch(watch)

    items = await _items(svc.db)
    history = await svc.history(await _id(svc, "1"))

    assert {i: item.score for i, item in items.items()} == {"1": runs[-1][2]}
    assert [(h.as_of, h.score) for h in history] == [
        (date(2026, 9, day), score) for day, score in kept
    ]


async def test_an_item_with_no_numbers_keeps_no_history(
    svc: ResearchService, site: FakeSite
) -> None:
    """A comment carries no score or reply count: a row a day would say
    nothing."""
    watch = await _watch(svc, "r", with_threads=True)
    site.results["r"] = [story("1", "Top")]
    site.threads["1"] = [story("1", "Top"), comment("2", "1", "Reply")]
    await svc.refresh_watch(watch)

    assert await svc.history(await _id(svc, "2")) == []


async def test_an_agent_reads_an_items_history_as_plain_rows(
    svc: ResearchService, site: FakeSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.research import tools

    monkeypatch.setattr(tools, "get_async_session", opens(svc.db))
    watch = await _watch(svc, "t")
    _on(monkeypatch, 1)
    site.results["t"] = [story("1", "Show: a template", score=12)]
    await svc.refresh_watch(watch)

    rows = result_data(await tools.research_history(await _id(svc, "1")))

    assert rows == [{"as_of": "2026-09-01", "score": 12, "comment_count": 0}]


@pytest.fixture
async def two_owners_watching(async_db_session: AsyncSession, site: FakeSite) -> None:
    """Two owners, a watch each, set up before the test so its own queries
    are the refresh's."""
    site.results = {"a": [story("1", "A")], "b": [story("2", "B")]}
    for owner, q in ((1, "a"), (2, "b")):
        await _watch(ResearchService(async_db_session, owner_user_id=owner), q)


@pytest.mark.queryspy(allow_n_plus_one=False)
@pytest.mark.usefixtures("two_owners_watching")
async def test_refreshing_every_watch_saves_in_one_pass(
    async_db_session: AsyncSession, site: FakeSite
) -> None:
    """The nightly job refreshes every watch of every owner. Each source is
    asked once per watch; the database is written once per source, not once
    per watch."""
    await refresh_every_watch(async_db_session)

    assert sorted(site.searched) == ["a", "b"]
    assert set(await _items(async_db_session)) == {"1", "2"}


def test_a_services_sources_module_registers_its_source(
    fake_service: Any,
) -> None:
    """A plugin keeps its source in its own ``sources.py``; the research
    service finds it on disk, so nothing else lists it."""
    fake_service(
        "demo_source",
        sources=(
            "from pydantic import BaseModel\n"
            "from app.services.research.service import Source, register_source\n"
            "class Q(BaseModel):\n"
            "    q: str\n"
            "async def nothing(*_):\n"
            "    return []\n"
            "register_source(Source(name='demo', title='Demo', query=Q,"
            " search=nothing, thread=nothing))\n"
        ),
    )
    try:
        registry.load_sources()

        assert "demo" in [s.name for s in registry.installed_sources()]
    finally:
        registry.unregister_source("demo")


def test_a_sources_aware_time_is_stored_as_naive_utc() -> None:
    """Every timestamp column is naive UTC; Postgres refuses an aware value
    for one, so a source's times are converted as the item is built."""
    from datetime import datetime, timedelta, timezone

    from app.services.research.domains.sources.registry import SourceItem

    item = SourceItem(
        external_id="1",
        kind="story",
        published_at=datetime(2026, 9, 1, 2, 0, tzinfo=timezone(timedelta(hours=2))),
    )

    assert item.published_at == datetime(2026, 9, 1, 0, 0)


async def test_a_sources_watches_search_at_once_and_share_a_thread(
    svc: ResearchService, site: FakeSite
) -> None:
    """One slow search holds up none of its source's other watches, and a
    thread two of them found is still read once."""
    for q in ("a", "b"):
        await svc.add_watch("fake", q, {"q": q}, with_threads=True)
    site.results = {"a": [story("1", "Both")], "b": [story("1", "Both")]}

    await refresh_every_watch(svc.db)

    assert site.most_at_once == 2
    assert site.read == ["1"]


async def test_the_nightly_job_refreshes_a_source_at_a_time(
    svc: ResearchService, site: FakeSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The job sweeps the sources with watches; each is refreshed on its
    own, so one source's outage or slow night costs only its watches."""
    from app.core import db
    from app.services.research import jobs
    from app.services.research.models import ResearchWatch

    svc.db.add(ResearchWatch(source="other", name="Elsewhere", query={}))
    fine = await _watch(svc, "ok")
    site.results["ok"] = [story("1", "Fine")]

    for opener in (db, jobs):  # the sweep's read, and each source's run
        monkeypatch.setattr(opener, "get_async_session", opens(svc.db))

    assert await jobs.refresh_research_watches_job() == ["fake", "other"]
    assert await jobs.refresh_research_watches_for("fake") == 1
    assert (await svc.get_watch(fine)).refreshed_at is not None
