"""Meetings search's index, in the meetings revision.

On Postgres the revision adds a GIN index over the English full-text
vector of the transcript's lines and of the note items. Postgres uses one
only for the very expression it was made of. SQLite needs none from a
revision (its FTS5 tables come with ``create_all``), and every revision
replays onto a scratch SQLite, so there it does nothing.
"""

import re
from pathlib import Path

import sqlalchemy as sa

from aegis.core.migration_generator import MEETINGS_MIGRATION
from tests.core._data_after import placed, run_data_after
from tests.core._templates import APP

SEARCH = APP / "services/meetings/domains/search/queries.py"


def test_the_index_is_of_the_words_the_search_reads(tmp_path: Path) -> None:
    searched: dict[str, dict[str, tuple[str, ...]]] = {}
    source = SEARCH.read_text()
    exec(source[source.index("_ENGLISH =") : source.index("# Each table's")], searched)  # noqa: S102
    reads = searched["_ENGINES"]["postgresql"][0]
    vector = reads.removeprefix("{table}, ").removesuffix(" AS v")

    upgrade = placed(
        tmp_path, "meetings", '    op.create_table("meeting_transcript_line")'
    )

    assert upgrade.index("create_table") < upgrade.index("USING gin")
    sql = "".join(re.findall(r'^ +"(.*)"$', upgrade, re.M))
    indexed = re.findall(r"ON (\w+) USING gin \((.+?\))\)", sql)
    assert indexed == [
        ("meeting_transcript_line", vector),
        ("meeting_note_item", vector),
    ]


def test_on_sqlite_it_does_nothing(conn: sa.Connection) -> None:
    conn.exec_driver_sql(
        "CREATE TABLE meeting_transcript_line (id INTEGER PRIMARY KEY, text TEXT)"
    )
    run_data_after(conn, MEETINGS_MIGRATION.data_after)
    assert sa.inspect(conn).get_indexes("meeting_transcript_line") == []
