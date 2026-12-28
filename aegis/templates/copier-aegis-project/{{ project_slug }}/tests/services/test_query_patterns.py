"""The query pattern, read from the app's source: a table that keeps its
deleted rows is read through ``live``, which leaves them out and asks whose
rows are wanted."""

from pathlib import Path
import textwrap

import pytest

from app.services.system import patterns
from app.services.system.query_patterns import QUERY
from tests._files import write_tree

TABLES = {
    "notes/models.py": """
        from sqlmodel import SQLModel
        from app.core.soft_deletes import SoftDeletes

        class Note(SoftDeletes, table=True): ...
        class Book(SQLModel, SoftDeletes, table=True): ...
        class Tag(SQLModel, table=True): ...
        """
}


def _project(
    monkeypatch: pytest.MonkeyPatch, root: Path, tables: dict[str, str]
) -> None:
    """A project of ``tables``, in place of this one: it may have none."""
    write_tree(root / "app", {p: textwrap.dedent(s) for p, s in tables.items()})
    monkeypatch.setattr(patterns, "PROJECT_ROOT", root)


@pytest.fixture(autouse=True)
def _notes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _project(monkeypatch, tmp_path, TABLES)


def _broken(root: Path, *reads: str) -> list[int]:
    """Which of ``reads``, each a function's body, break the rule."""
    source = "from app.notes.models import Book, Note, Note as Paper, Tag\n" + "".join(
        f"async def read_{n}(db):\n    {body}\n" for n, body in enumerate(reads)
    )
    write_tree(root / "app", {"notes/queries.py": source})
    (rule,) = patterns.report(QUERY, root / "app").rules
    return [int(i.label.rpartition("_")[2]) for i in rule.violations]


def test_a_routes_answer_is_no_read(tmp_path: Path) -> None:
    """``@router.get(..., response_model=...)`` is no row got by its id."""
    source = """from app.notes.models import Note
@router.get("/notes", response_model=list[Note])
async def notes(svc): return await svc.notes()
"""
    write_tree(tmp_path / "app", {"notes/router.py": source})
    (rule,) = patterns.report(QUERY, tmp_path / "app").rules
    assert not rule.violations


def test_the_rule_holds_a_change() -> None:
    assert all(rule.gate for rule in QUERY.rules)


def test_a_table_with_deleted_rows_read_by_hand_is_flagged(tmp_path: Path) -> None:
    """Whole or a column of it, by id, joined to, as an alias or by another
    name; and with its own deleted check, which the next one forgets."""
    reads = (
        "return await db.exec(select(Note))",
        "return await db.exec(select(func.count(Note.id)))",
        "return await db.exec(select(func.count()).select_from(Note))",
        "return await db.get(Note, 1)",
        "from app.models import Note as _Note; return await db.get(_Note, 1)",
        "return await db.exec(select(Tag).join(Note, Note.id == Tag.note_id))",
        "return await db.exec(select(aliased(Note)))",
        "n = aliased(Note); return await db.exec(select(n.id))",
        "return await db.exec(select(Note.id).outerjoin(Tag, Tag.id == Note.tag_id))",
        "return await db.exec(select(Paper))",
        "return await db.exec(select(Note).where(Note.deleted_at.is_(None)))",
    )
    assert _broken(tmp_path, *reads) == list(range(len(reads)))


def test_through_live_it_is_not(tmp_path: Path) -> None:
    """Nor is a table with nothing deleted in it, a row written, or one only
    looked up beside what is read, which a filter would drop."""
    reads = (
        "return await db.exec(live(Note, 1))",
        "return await db.exec(select(Note.id).where(*live_filters(Note, 1)))",
        "return await db.exec(select(Tag))",
        "db.add(Note(id=1))",
        "n = aliased(Note); return select(n.id).where(*live_filters(n, 1))",
        "return select(Tag, Note.id).outerjoin(Note, Note.id == Tag.note_id)",
        "return select(Tag, Note.id).join(Note, Note.id == Tag.note_id, isouter=True)",
    )
    assert _broken(tmp_path, *reads) == []


def test_each_table_is_asked_for_its_own(tmp_path: Path) -> None:
    both = "return await db.exec(live(Note, 1).join(Book, Book.id == Note.book_id))"

    assert _broken(tmp_path, both) == [0]


@pytest.mark.parametrize("tables", [{}, TABLES])
def test_a_project_with_no_such_table_is_not_held_to_it(
    tables: dict[str, str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Nor said to be: its queries would all be new breaches the day it gets
    one."""
    _project(monkeypatch, tmp_path / "other", tables)

    assert (QUERY.key in patterns.installed_patterns()) == bool(tables)
    assert ("query.through-live" in patterns.checks()) == bool(tables)
