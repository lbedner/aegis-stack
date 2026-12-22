"""Agent model pins move from free-text ``model_id`` to ``llm_id`` without
failing or dropping ``model_id`` before ``llm_id`` exists (#2444).
"""

from __future__ import annotations

import sqlalchemy as sa

from aegis.core.migration_generator import AGENTS_MIGRATION
from tests.core._data_after import run_data_after


def _upgrade(conn: sa.Connection) -> None:
    run_data_after(conn, AGENTS_MIGRATION.data_after)


def test_replay_with_model_id_and_no_llm_id_preserves_pin() -> None:
    """An older ``003_ai_agents.py`` creates ``agent.model_id`` before ``llm_id``
    exists: replaying ``AGENTS_MIGRATION.data_after`` must neither fail with
    ``no such column: llm_id`` nor drop ``model_id`` prematurely.
    """
    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE large_language_model "
            "(id INTEGER PRIMARY KEY, model_id VARCHAR NOT NULL)"
        )
        conn.exec_driver_sql(
            "CREATE TABLE agent (id INTEGER PRIMARY KEY, slug VARCHAR NOT NULL, "
            "model_id VARCHAR)"
        )
        conn.exec_driver_sql("CREATE INDEX ix_agent_model_id ON agent (model_id)")
        conn.exec_driver_sql(
            "INSERT INTO large_language_model (id, model_id) VALUES (7, 'gpt-4o')"
        )
        conn.exec_driver_sql(
            "INSERT INTO agent (id, slug, model_id) VALUES (1, 'coder', 'gpt-4o')"
        )

        # Replay before llm_id exists: no error, model_id and index stay intact.
        _upgrade(conn)

        inspector = sa.inspect(conn)
        cols = {c["name"] for c in inspector.get_columns("agent")}
        assert "model_id" in cols
        assert "llm_id" not in cols
        assert "ix_agent_model_id" in {
            i["name"] for i in inspector.get_indexes("agent")
        }
        assert (
            conn.exec_driver_sql("SELECT model_id FROM agent WHERE id = 1").scalar()
            == "gpt-4o"
        )

        # Later update revision adds llm_id, then runs data_after again:
        # model_id carries over into llm_id and the legacy column/index drop.
        conn.exec_driver_sql("ALTER TABLE agent ADD COLUMN llm_id INTEGER")
        _upgrade(conn)

        inspector = sa.inspect(conn)
        cols = {c["name"] for c in inspector.get_columns("agent")}
        assert "llm_id" in cols
        assert "model_id" not in cols
        assert "ix_agent_model_id" not in {
            i["name"] for i in inspector.get_indexes("agent")
        }
        assert (
            conn.exec_driver_sql("SELECT llm_id FROM agent WHERE id = 1").scalar() == 7
        )


def test_agent_model_carry_over_maps_listed_and_clears_unlisted_pins() -> None:
    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE large_language_model "
            "(id INTEGER PRIMARY KEY, model_id VARCHAR NOT NULL)"
        )
        conn.exec_driver_sql(
            "CREATE TABLE agent (id INTEGER PRIMARY KEY, slug VARCHAR NOT NULL, "
            "model_id VARCHAR, llm_id INTEGER)"
        )
        conn.exec_driver_sql(
            "INSERT INTO large_language_model (id, model_id) VALUES (12, 'claude-sonnet')"
        )
        conn.exec_driver_sql(
            "INSERT INTO agent (id, slug, model_id) VALUES "
            "(1, 'listed', 'claude-sonnet'), "
            "(2, 'unlisted', 'retired-model'), "
            "(3, 'unpinned', NULL)"
        )

        _upgrade(conn)

        rows = conn.exec_driver_sql("SELECT slug, llm_id FROM agent ORDER BY id").all()
        assert rows == [("listed", 12), ("unlisted", None), ("unpinned", None)]
        assert "model_id" not in {
            c["name"] for c in sa.inspect(conn).get_columns("agent")
        }


def test_replay_with_legacy_memory_tables_before_context_tables_is_safe() -> None:
    """Older schemas that have ``memory_module``/``agent.memory_modules`` before
    ``context_module``/``agent.context_modules`` exist are left intact until the
    target table and column are added.
    """
    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE memory_module (id INTEGER PRIMARY KEY, slug VARCHAR NOT NULL)"
        )
        conn.exec_driver_sql(
            "CREATE TABLE agent (id INTEGER PRIMARY KEY, slug VARCHAR NOT NULL, "
            "memory_modules JSON NOT NULL DEFAULT '[]')"
        )
        conn.exec_driver_sql(
            "INSERT INTO memory_module (id, slug) VALUES (1, 'app_map')"
        )
        conn.exec_driver_sql(
            "INSERT INTO agent (id, slug, memory_modules) "
            "VALUES (1, 'assistant', '[\"app_map\"]')"
        )

        _upgrade(conn)

        inspector = sa.inspect(conn)
        assert inspector.has_table("memory_module")
        assert "memory_modules" in {c["name"] for c in inspector.get_columns("agent")}
        assert (
            conn.exec_driver_sql(
                "SELECT memory_modules FROM agent WHERE id = 1"
            ).scalar()
            == '["app_map"]'
        )
