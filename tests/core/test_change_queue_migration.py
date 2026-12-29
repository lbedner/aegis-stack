"""The propose/approve queue's table, out of finance and into its own revision.

``pending_change`` ships with any stack that can propose (finance, the
tracker, or AI on a persistent backend). A project that had the queue as
``finance_pending_change`` keeps its rows, ids included: chat transcripts
point at them by id.
"""

from pathlib import Path

import sqlalchemy as sa

from aegis.core.migration_generator import CHANGE_QUEUE_MIGRATION
from tests.core._data_after import placed, rows, run_data_after

_COLUMNS = (
    "id INTEGER PRIMARY KEY, owner_user_id INTEGER, "
    "change_type VARCHAR(64) NOT NULL, payload JSON NOT NULL, "
    "proposed_by_agent VARCHAR(64), conversation_id VARCHAR(64), "
    "batch_id VARCHAR(36), status VARCHAR(16) NOT NULL, result JSON NOT NULL, "
    "created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL, "
    "resolved_at DATETIME"
)


def test_the_carry_over_runs_after_the_table_exists(tmp_path: Path) -> None:
    upgrade = placed(tmp_path, "change_queue", '    op.create_table("pending_change")')
    assert upgrade.index("create_table") < upgrade.index("finance_pending_change")


def test_finance_rows_move_with_their_ids(conn: sa.Connection) -> None:
    conn.exec_driver_sql(f"CREATE TABLE finance_pending_change ({_COLUMNS})")
    conn.exec_driver_sql(f"CREATE TABLE pending_change ({_COLUMNS})")
    conn.exec_driver_sql(
        "INSERT INTO finance_pending_change (id, change_type, payload, status,"
        " result, created_at, updated_at) VALUES (7, 'transaction.categorize',"
        " '{}', 'approved', '{}', '2026-09-01', '2026-09-01')"
    )

    # Once more, as each later revision of its group does.
    for _ in range(2):
        run_data_after(conn, CHANGE_QUEUE_MIGRATION.data_after)

    assert rows(conn, "SELECT id, change_type, status FROM pending_change") == [
        (7, "transaction.categorize", "approved")
    ]
    assert not sa.inspect(conn).has_table("finance_pending_change")
