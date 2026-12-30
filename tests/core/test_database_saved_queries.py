"""The database component keeps Query's saved queries in a table of its
own (``app/components/database``): a revision where the stack already
migrates, last, so an existing project's revisions keep their numbers; a
database-only stack, which ships no alembic, makes it with ``create_all``."""

from aegis.core.migration_generator import get_services_needing_migrations
from tests.core.conftest import init_answers


def test_a_database_migrates_its_own_tables_last() -> None:
    """The audit log is its own revision, so a project that already has the
    database's gets it as one more on update; so are the outside systems
    read into the twin, after it."""
    context = init_answers("database", "deploy", "mcp")
    assert get_services_needing_migrations(context)[-3:] == [
        "database",
        "database_audit",
        "database_outside",
    ]


def test_a_stack_that_migrates_nothing_else_gets_no_revision_for_it() -> None:
    """Database-only stays without migration machinery; no database, no table."""
    for components in ([], ["database"]):
        context = init_answers(*components)
        assert get_services_needing_migrations(context) == []
