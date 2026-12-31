"""The service pattern, read from the service source files.

A service function that touches the database takes its session from the
caller and never opens one; the caller (a route's dependency, a job, a
task) owns the unit of work. Entry points with no caller (jobs, health
checks) open the one session and pass it down.
"""

from pathlib import Path

import pytest

from app.services.system import patterns
from app.services.system.service_patterns import SERVICE
from tests._files import write_source
from tests._patterns import broken


def _findings(root: Path) -> dict[str, list[str]]:
    return broken(patterns.report(SERVICE, root))


@pytest.mark.parametrize(
    ("rule", "source", "flagged"),
    [
        (
            "takes-session",
            """
            async def save(text: str) -> None:
                async with get_async_session() as session:
                    session.add(text)
            """,
            "save",
        ),
        (
            "required-session",
            """
            class Store:
                async def count(self, session: AsyncSession | None = None) -> int:
                    return await session.scalar(select(1))
            """,
            "Store.count",
        ),
    ],
    ids=["opens its own", "takes it if handed one"],
)
def test_a_function_not_handed_its_session_is_flagged(
    tmp_path: Path, rule: str, source: str, flagged: str
) -> None:
    write_source(tmp_path, "notes/store.py", source)

    assert _findings(tmp_path)[rule] == [f"notes/store.py: {flagged}"]


def test_entry_points_may_open_the_session(tmp_path: Path) -> None:
    """A job, a health check, an agent's tool and a function marked
    ``@unit_of_work`` have no caller holding a session to hand down: each
    opens the one."""
    modules = (
        "notes/jobs.py",
        "notes/health.py",
        "notes/health_store.py",
        "notes/tools.py",
    )
    for module in modules:
        write_source(
            tmp_path,
            module,
            """
            async def run() -> None:
                async with get_async_session() as session:
                    await prune(session)
            """,
        )
    write_source(
        tmp_path,
        "notes/lookups.py",
        """
        async def note_tags() -> NoteTags:
            async with get_async_session() as session:
                return await tags(session)

        register_tool("note_tags", note_tags, effect="read")
        """,
    )
    write_source(
        tmp_path,
        "notes/spoken.py",
        """
        @unit_of_work
        async def said_by(name: str) -> Clip:
            async with get_async_session() as session:
                return await reference(session, name)
        """,
    )
    assert _findings(tmp_path)["takes-session"] == []


def test_a_record_handed_back_as_a_dict_is_flagged(tmp_path: Path) -> None:
    """A model, not keys no type checker holds; a label's counts (``dict[str,
    int]``) are figures, not a record. A registered tool's answer is held
    too, whether it reads the database or not: its schema is what code mode
    and an MCP client are typed by."""
    write_source(
        tmp_path,
        "notes/queries.py",
        """
        async def counts(session: AsyncSession) -> dict[str, Any]:
            return {"notes": 1}

        async def summary(session: AsyncSession) -> NoteCounts:
            return NoteCounts(notes=1)

        async def by_tag(session: AsyncSession) -> dict[str, int]:
            return {"work": 1}

        async def maybe(session: AsyncSession) -> dict[str, Any] | None:
            return None
        """,
    )
    write_source(
        tmp_path,
        "notes/lookups.py",
        """
        async def note_counts(session: AsyncSession) -> dict[str, Any]:
            return (await summary(session)).model_dump(mode="json")

        async def note_tags(session: AsyncSession) -> NoteTags:
            return NoteTags()

        async def note_words(text: str) -> dict[str, Any]:
            return {"words": len(text.split())}

        def _plain(text: str) -> dict[str, Any]:
            return {"text": text}

        register_tool(
            "note_counts", note_counts, description="Notes", effect="read"
        )
        register_tool("note_tags", func=note_tags, effect="read")
        register_tool("note_words", note_words, effect="read")
        """,
    )
    assert _findings(tmp_path)["returns-model"] == [
        "notes/lookups.py: note_counts",
        "notes/lookups.py: note_words",
        "notes/queries.py: counts",
        "notes/queries.py: maybe",
    ]


def test_a_required_session_follows_and_becomes_the_example(tmp_path: Path) -> None:
    write_source(
        tmp_path,
        "notes/store.py",
        """
        async def count(session: AsyncSession, owner_id: int) -> int:
            \"\"\"How many notes the owner has.\"\"\"
            return await session.scalar(select(1))
        """,
    )
    report = patterns.report(SERVICE, tmp_path)
    assert [i.findings for i in report.instances] == [[]]
    assert report.canonical is not None
    code, path = patterns.source(SERVICE.function(report.canonical.target))
    assert "async def count" in code and path.endswith("store.py")


def test_the_shipped_services_are_found() -> None:
    """The app's own, by default: a read every stack ships is among them."""
    found = {i.label for i in patterns.report(SERVICE).instances}

    assert "system/ontology_reads.py: ontology" in found
