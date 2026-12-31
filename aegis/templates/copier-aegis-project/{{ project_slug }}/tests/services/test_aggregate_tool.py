"""``aggregate``: what each part holds (``app.core.aggregates``), listed and
read by an agent."""

from contextlib import nullcontext

from pydantic import BaseModel
import pytest

from app.core import aggregates, ranges
from app.core.aggregates import Aggregate
from app.core.cache import CacheService
from app.core.figures import FIGURES
from app.core.tools import result_data
from app.services.system.aggregate_reads import aggregate, listed


class Counted(BaseModel):
    model_config = FIGURES

    by: dict[str, int]


@pytest.fixture
def declared(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two parts' aggregates."""

    async def runs(session: object, days: int | None) -> Counted:
        return Counted(by={"backup": 3 if days == 7 else 9})

    async def tags(session: object, days: int | None) -> Counted:
        return Counted(by={"tax": 2})

    found = {
        "scheduler.runs": Aggregate("runs", "Job runs by job", runs),
        "documents.tags": Aggregate("tags", "Documents by tag", tags),
    }
    monkeypatch.setattr(aggregates, "declared", lambda: found)
    cache = CacheService()
    monkeypatch.setattr(aggregates, "get_cache", lambda: cache)
    monkeypatch.setattr(aggregates, "_session", nullcontext)


@pytest.mark.usefixtures("declared")
async def test_the_aggregates_say_what_each_counts_and_the_windows() -> None:
    offered = result_data(await aggregate())

    assert offered["aggregates"] == [
        {
            "name": "documents.tags",
            "about": "Documents by tag",
            "figures": "{by: {str: int}}",
        },
        {
            "name": "scheduler.runs",
            "about": "Job runs by job",
            "figures": "{by: {str: int}}",
        },
    ]
    assert offered["windows"] == list(ranges.DAYS)  # never "everything"'s 9999


@pytest.mark.usefixtures("declared")
async def test_an_aggregate_reads_as_figures() -> None:
    assert result_data(await aggregate("scheduler.runs", 7)) == {"by": {"backup": 3}}
    assert result_data(await aggregate("scheduler.runs")) == {"by": {"backup": 9}}


@pytest.mark.usefixtures("declared")
def test_the_app_map_names_each_aggregate() -> None:
    """She uses what her map names (the worker queues, 2026-10-25), and
    reads a result whose keys she was told: one typed only ``BaseModel``
    cost her a run to list them and another to read them (2026-12-16)."""
    assert listed() == (
        "Aggregates (the aggregate tool reads each; days 1, 7, 14, 30, 90, "
        "365 or all; each with the figures it returns):\n"
        "- documents.tags: Documents by tag {by: {str: int}}\n"
        "- scheduler.runs: Job runs by job {by: {str: int}}"
    )
