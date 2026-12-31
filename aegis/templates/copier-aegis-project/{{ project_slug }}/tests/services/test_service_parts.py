"""The parts pattern: each service checked against the service standard
(``docs/services/index.md``), read from a project tree: which parts it
has, which rules it breaks, with the ``path:line`` that shows it."""

from pathlib import Path

import pytest

from app.core import source_index
from app.services.system import pattern_findings, patterns, service_parts
from app.services.system.service_parts import PARTS
from tests._files import write_source
from tests._patterns import broken

ROUTER = "app/components/backend/api/notes/router.py"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A service with every part, following every rule."""
    for module in ("__init__", "service", "models", "health"):
        write_source(tmp_path, f"app/services/notes/{module}.py")
    write_source(
        tmp_path,
        "app/services/notes/queries.py",
        """
        async def count(session):
            return (await session.exec(select(1))).one()
        """,
    )
    write_source(
        tmp_path,
        "app/services/notes/jobs.py",
        """
        async def prune_job() -> None:
            pass

        JOBS = [prune_job]
        """,
    )
    write_source(tmp_path, ROUTER, "async def read() -> None:\n    pass\n")
    write_source(
        tmp_path, "tests/test_notes.py", "from app.services.notes import service\n"
    )
    return tmp_path


def _report(root: Path) -> patterns.Report:
    return patterns.report(PARTS, root)


def _broken(root: Path) -> dict[str, list[str]]:
    return broken(_report(root))


def _evidence(root: Path, check: str) -> list[str]:
    found = pattern_findings.findings(_report(root))
    return [e for f in found if f.check == f"parts.{check}" for e in f.evidence]


def _breaks(root: Path, rule: str, *evidence: str) -> None:
    """The one service breaks ``rule``, at these places and no other."""
    assert _broken(root)[rule] == ["service:notes"]
    assert _evidence(root, rule) == list(evidence)


def test_a_service_with_every_part_breaks_nothing(project: Path) -> None:
    report = _report(project)
    assert [i.label for i in report.instances] == ["service:notes"]
    assert not any(_broken(project).values())
    assert all(s.followed == s.applicable == 1 for s in report.steps)
    assert report.canonical is not None


def test_a_missing_health_check_is_flagged(project: Path) -> None:
    (project / "app/services/notes/health.py").unlink()
    _breaks(project, "has-health", "app/services/notes/__init__.py:1")


def test_a_job_nothing_runs_is_flagged(project: Path) -> None:
    write_source(
        project,
        "app/services/notes/jobs.py",
        """
        async def prune_job() -> None:
            pass


        async def forgotten_job() -> None:
            pass

        JOBS = [prune_job]
        """,
    )
    _breaks(project, "jobs-wired", "app/services/notes/jobs.py:6")


def test_a_job_called_from_elsewhere_is_wired(project: Path) -> None:
    write_source(
        project, "app/services/notes/jobs.py", "async def prune_job():\n    pass\n"
    )
    write_source(
        project,
        "app/services/notes/scheduled_jobs.py",
        "from app.services.notes.jobs import prune_job\n",
    )
    assert _broken(project)["jobs-wired"] == []


def test_a_router_querying_the_database_is_flagged(project: Path) -> None:
    write_source(
        project,
        ROUTER,
        """
        from sqlmodel import select

        async def read(session) -> None:
            return (await session.exec(select(1))).all()
        """,
    )
    _breaks(project, "router-no-db", f"{ROUTER}:2", f"{ROUTER}:5")


def test_a_read_outside_queries_is_flagged_but_a_seed_is_not(project: Path) -> None:
    read = "async def all(session):\n    return await session.exec(q)\n"
    write_source(project, "app/services/notes/store.py", read)
    write_source(project, "app/services/notes/seed.py", read)
    _breaks(project, "reads-in-queries", "app/services/notes/store.py:2")


def test_a_write_outside_queries_is_no_read(project: Path) -> None:
    """``.exec(`` of a ``delete``, ``update`` or ``insert`` (directly, or
    the name it was assigned to) writes; only the ``select`` reads."""
    write_source(
        project,
        "app/services/notes/store.py",
        """
        async def prune(session):
            await session.exec(delete(Note).where(Note.old))
            await session.exec(update(Note).values(seen=True))
            await session.exec(sa.insert(Note).values(x=1))
            stmt = delete(Note)
            await session.exec(stmt)
            return await session.exec(select(Note))
        """,
    )
    assert _evidence(project, "reads-in-queries") == ["app/services/notes/store.py:8"]


def test_logic_outside_a_standard_file_belongs_in_a_domain(project: Path) -> None:
    """The standard names a service's top-level files (``PIECES``); any
    other module or package is a subsystem, which lives under domains/."""
    for module in (
        "slugs.py",
        "providers/__init__.py",
        "providers/stripe.py",
        "domains/__init__.py",
        "domains/tags/__init__.py",
        "schemas.py",
        "tools.py",
        "change_types.py",
        "adapters/__init__.py",
        "adapters/plaid.py",
        "seed.py",
    ):
        write_source(project, f"app/services/notes/{module}")
    _breaks(
        project,
        "domains",
        "app/services/notes/providers/__init__.py:1",
        "app/services/notes/slugs.py:1",
    )


def test_another_service_is_reached_through_its_facade(project: Path) -> None:
    """Importing another service's domains, adapters, queries or models
    reaches past its facade; its service.py, schemas or deps do not."""
    for module in ("__init__", "service", "domains/__init__", "domains/tags"):
        write_source(project, f"app/services/tags/{module}.py")
    write_source(
        project,
        "app/services/notes/service.py",
        """
        from app.services.tags.service import tag
        from app.services.tags.domains.tags import put, take
        """,
    )
    write_source(project, ROUTER, "from app.services.tags.domains import tags\n")
    _breaks(project, "through-facade", "app/services/notes/service.py:3", f"{ROUTER}:1")


def test_a_way_in_reaches_its_own_service_through_its_facade(project: Path) -> None:
    """Its router, a tool, a job, the CLI or a page importing its own
    service's domains, queries or models skips its facade; its service.py
    or adapters, its internals importing each other, a test, and another
    service (``through-facade``'s) do not."""
    write_source(project, "app/services/notes/domains/__init__.py")
    write_source(
        project,
        "app/services/notes/domains/tags.py",
        "from app.services.notes.queries import count\n",
    )
    write_source(
        project,
        "app/services/notes/tools.py",
        """
        from app.services.notes.service import read
        from app.services.notes.queries import count
        """,
    )
    write_source(project, ROUTER, "from app.services.notes.models import Note\n")
    write_source(
        project,
        "app/cli/notes.py",
        """
        from app.services.notes.adapters import feed
        from app.services.notes.domains import tags
        """,
    )
    write_source(
        project, "tests/test_tags.py", "from app.services.notes.domains import tags\n"
    )
    write_source(project, "app/services/tags/__init__.py")
    write_source(
        project,
        "app/services/tags/service.py",
        "from app.services.notes.domains import tags\n",
    )
    _breaks(
        project,
        "own-facade",
        f"{ROUTER}:1",
        "app/services/notes/tools.py:3",
        "app/cli/notes.py:3",
    )


def test_what_a_page_uses_and_no_route_offers_is_flagged(project: Path) -> None:
    """A function or a method (an inherited one too) a frontend uses and
    the API does not is pointed at where it is defined; one a route uses too, one no page uses,
    a field of a method's name, one that only words what was read, and a route's wiring are not."""
    write_source(
        project,
        "app/services/notes/domains/tags.py",
        """
        from app.services.notes.domains.kept import Kept

        class Tags(Kept):
            async def add(self): ...
            async def rename(self): ...
            async def prune(self): ...
            async def total(self): ...

        async def tally(session): ...
        async def merge(session): ...
        def worded(tag): ...
        """,
    )
    write_source(project, "app/services/notes/domains/__init__.py")
    write_source(
        project,
        "app/services/notes/domains/kept.py",
        "class Kept:\n    async def count(self): ...\n",
    )
    write_source(
        project,
        "app/services/notes/service.py",
        "from app.services.notes.domains.tags import Tags, merge, tally, worded\n",
    )
    write_source(project, "app/services/notes/deps.py", "async def get_tags(): ...\n")
    write_source(
        project,
        "app/components/web_frontend/notes.py",
        """
        from app.services.notes import service
        from app.services.notes.deps import get_tags
        from app.services.notes.service import Tags, tally, worded

        async def page(tags: Tags):
            await tags.add()
            await Tags().rename()
            await tags.count()
            print(tags.total)
            await service.merge(None)
        """,
    )
    write_source(
        project,
        ROUTER,
        """
        from app.services.notes.service import Tags, tally

        async def add(tags: Tags):
            await tags.add()
        """,
    )
    _breaks(
        project,
        "api-parity",
        "app/services/notes/domains/kept.py:2",
        "app/services/notes/domains/tags.py:6",
        "app/services/notes/domains/tags.py:11",
    )
    found = pattern_findings.findings(_report(project))
    assert not any(f.blocking for f in found if f.check == "parts.api-parity")


def _lines(count: int) -> str:
    return "x = 1\n" * count


def test_a_file_past_its_size_budget_is_flagged(project: Path) -> None:
    """A file is what an agent loads whole: logic past 500 lines is flagged,
    a list (models, schemas) only past 900."""
    write_source(project, "app/services/notes/service.py", _lines(501))
    for listing in ("models", "schemas"):  # two, so neither is most of it
        write_source(project, f"app/services/notes/{listing}.py", _lines(800))
    _breaks(project, "size", "app/services/notes/service.py:1")
    index = source_index.at(project)
    note = service_parts.size_note("app/services/notes/service.py", index)
    assert note == "501 lines; the limit is 500"


def test_one_file_holding_most_of_its_package_is_flagged(project: Path) -> None:
    """Under every cap, a package of stubs around one long file is still one
    file wearing a folder: its largest, past 40% of it and 400 lines."""
    folder = "app/services/notes/domains/tags"
    write_source(project, f"{folder}/__init__.py", _lines(100))
    write_source(project, f"{folder}/rules.py", _lines(450))
    write_source(project, f"{folder}/names.py", _lines(300))
    assert _evidence(project, "size") == [f"{folder}/rules.py:1"]
    write_source(project, f"{folder}/names.py", _lines(460))
    assert _evidence(project, "size") == [f"{folder}/names.py:1"]
    note = service_parts.size_note(f"{folder}/names.py", source_index.at(project))
    assert note == "460 of the 1,010 lines in its folder: too much for one file"


def test_parts_a_service_lacks_are_counted_not_failed(project: Path) -> None:
    """Optional parts are inventory: a service with no jobs or router has
    fewer parts, and breaks no rule for it."""
    (project / "app/services/notes/jobs.py").unlink()
    (project / ROUTER).unlink()
    report = _report(project)
    steps = {s.label: s.followed for s in report.steps}
    assert steps["Jobs"] == steps["Router"] == 0
    assert not any(_broken(project).values())
    # Nor does it miss them: only an expected part (``EXPECTED``) is missed.
    assert report.instances[0].missed == []
    (project / "tests/test_notes.py").unlink()
    assert _report(project).instances[0].missed == ["Tests"]


def test_a_service_that_reads_nothing_lacks_no_queries(project: Path) -> None:
    """Queries holds a service's reads: one with none needs no module for
    them, so it is not missing one; a read with nowhere to live is."""
    (project / "app/services/notes/queries.py").unlink()
    steps = {s.label: s.followed for s in _report(project).steps}
    assert steps["Queries"] == 1
    write_source(
        project,
        "app/services/notes/service.py",
        "async def count(session):\n    return await session.exec(select(1))\n",
    )
    steps = {s.label: s.followed for s in _report(project).steps}
    assert steps["Queries"] == 0


def test_findings_are_typed_and_fingerprinted(project: Path) -> None:
    (project / "app/services/notes/health.py").unlink()
    first = pattern_findings.findings(_report(project))
    assert first == pattern_findings.findings(_report(project))
    (finding,) = first
    assert finding.check == "parts.has-health"
    assert finding.subject == "service:notes"
    assert finding.severity == "error"
    assert finding.why and finding.action


def test_a_fingerprint_changes_with_its_evidence(project: Path) -> None:
    unwired = "async def prune_job():\n    pass\n"
    write_source(project, "app/services/notes/jobs.py", unwired)
    (before,) = pattern_findings.findings(_report(project))
    write_source(project, "app/services/notes/jobs.py", "\n" + unwired)
    (after,) = pattern_findings.findings(_report(project))
    assert before.evidence != after.evidence
    assert before.fingerprint != after.fingerprint
