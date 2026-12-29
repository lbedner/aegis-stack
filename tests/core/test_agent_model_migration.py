"""What the agents revision carries over from the names it retires.

A revision derived from the models only adds (``migrate_gen``): the new
table or column arrives beside the old one, and the agents revision's data
statements move what the old one held, ids included, then drop it. They run
with every later revision of the group too, so on a project whose new names
are not there yet they must leave the old ones alone.
"""

import sqlalchemy as sa

from aegis.core.migration_generator import AGENTS_MIGRATION
from tests.core._data_after import columns, rows, run_data_after

_MODULE = (
    "id INTEGER PRIMARY KEY, slug VARCHAR NOT NULL, name VARCHAR NOT NULL, "
    "description VARCHAR, category VARCHAR, prompt_content VARCHAR, "
    "fetch_function VARCHAR, context_key VARCHAR NOT NULL, "
    "supports_days_back BOOLEAN NOT NULL, default_days_back INTEGER, "
    "priority INTEGER NOT NULL, token_estimate INTEGER NOT NULL, "
    "is_active BOOLEAN NOT NULL, created_at DATETIME NOT NULL, "
    "updated_at DATETIME NOT NULL"
)


def _agent_table(conn: sa.Connection, *also: str) -> None:
    held = ", ".join(["id INTEGER PRIMARY KEY, slug VARCHAR NOT NULL", *also])
    conn.exec_driver_sql(f"CREATE TABLE agent ({held})")


def _upgrade(conn: sa.Connection) -> None:
    run_data_after(conn, AGENTS_MIGRATION.data_after)


def test_a_model_pin_waits_for_its_column_then_moves(conn: sa.Connection) -> None:
    """``model_id`` was free text; ``llm_id`` points at the catalog, so a
    model it no longer lists is let go (#2444)."""
    conn.exec_driver_sql(
        "CREATE TABLE large_language_model "
        "(id INTEGER PRIMARY KEY, model_id VARCHAR NOT NULL)"
    )
    conn.exec_driver_sql("INSERT INTO large_language_model VALUES (12, 'listed-model')")
    _agent_table(conn, "model_id VARCHAR")
    conn.exec_driver_sql("CREATE INDEX ix_agent_model_id ON agent (model_id)")
    pins = [("a", "listed-model"), ("b", "retired-model"), ("c", None)]
    conn.exec_driver_sql("INSERT INTO agent (slug, model_id) VALUES (?, ?)", pins)

    _upgrade(conn)

    assert rows(conn, "SELECT slug, model_id FROM agent") == pins
    assert [i["name"] for i in sa.inspect(conn).get_indexes("agent")] == [
        "ix_agent_model_id"
    ]

    conn.exec_driver_sql("ALTER TABLE agent ADD COLUMN llm_id INTEGER")
    _upgrade(conn)

    assert rows(conn, "SELECT slug, llm_id FROM agent") == [
        ("a", 12),
        ("b", None),
        ("c", None),
    ]
    assert columns(conn, "agent") == {"id", "slug", "llm_id"}
    assert sa.inspect(conn).get_indexes("agent") == []


def test_memory_modules_wait_for_the_new_names_then_move(conn: sa.Connection) -> None:
    conn.exec_driver_sql(f"CREATE TABLE memory_module ({_MODULE})")
    conn.exec_driver_sql(
        "INSERT INTO memory_module (id, slug, name, context_key,"
        " supports_days_back, priority, token_estimate, is_active,"
        " created_at, updated_at) VALUES (4, 'app_map', 'App map', 'map',"
        " 0, 10, 0, 1, '2026-11-01', '2026-11-01')"
    )
    _agent_table(conn, "memory_modules JSON NOT NULL DEFAULT '[]'")
    conn.exec_driver_sql(
        "INSERT INTO agent (slug, memory_modules) VALUES ('assistant', '[\"app_map\"]')"
    )

    _upgrade(conn)

    assert rows(conn, "SELECT id, slug FROM memory_module") == [(4, "app_map")]
    assert rows(conn, "SELECT memory_modules FROM agent") == [('["app_map"]',)]

    # What context modules have since gained comes by its server default.
    conn.exec_driver_sql(
        f"CREATE TABLE context_module ({_MODULE}, "
        "per_subject BOOLEAN NOT NULL DEFAULT 0)"
    )
    conn.exec_driver_sql(
        "ALTER TABLE agent ADD COLUMN context_modules JSON NOT NULL DEFAULT '[]'"
    )
    # Again, as each later revision of its group does, with no old names left.
    for _ in range(2):
        _upgrade(conn)

        assert rows(conn, "SELECT id, slug FROM context_module") == [(4, "app_map")]
        assert rows(conn, "SELECT context_modules FROM agent") == [('["app_map"]',)]
        assert not sa.inspect(conn).has_table("memory_module")
        assert columns(conn, "agent") == {"id", "slug", "context_modules"}
