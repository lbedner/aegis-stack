"""Where a revision's data statements go, and what they may empty.

``AI_MIGRATION.cleared_tables`` exists for the one revision that added a
required column the old catalog rows could not supply. It was prepended to
EVERY generated ``NNN_ai.py``, so adding voice (new tables only) wiped the
synced deployments and prices, and usage costs read zero (#1259, found in
aegis-steward).
"""

from pathlib import Path

import pytest

from aegis.core.migration_generator import ServiceMigrationSpec
from tests.core._data_after import placed

CATALOG = {"llm_price", "llm_deployment"}


@pytest.mark.parametrize(
    ("body", "cleared"),
    [
        # Only a table of its own.
        (
            """    op.create_table(
        "voice_usage",
        sa.Column("id", sa.Integer(), nullable=False),
    )""",
            None,
        ),
        (
            """    with op.batch_alter_table("llm_price", schema=None) as batch_op:
        batch_op.add_column(sa.Column("org_id", sa.Integer(), nullable=False))""",
            "llm_price",
        ),
        (
            """    op.add_column(
        "llm_deployment", sa.Column("org_id", sa.Integer(), nullable=False)
    )""",
            "llm_deployment",
        ),
        # A column that may be empty needs nothing from the old rows.
        (
            """    with op.batch_alter_table("llm_price", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("input_cost_per_second", sa.Float(), nullable=True)
        )
    op.add_column(
        "llm_deployment", sa.Column("note", sa.String(), nullable=True)
    )""",
            None,
        ),
    ],
)
def test_only_a_table_given_a_required_column_is_cleared(
    tmp_path: Path, body: str, cleared: str | None
) -> None:
    upgrade = placed(tmp_path, "ai", body)

    assert {t for t in CATALOG if f"DELETE FROM {t}" in upgrade} == {cleared} - {None}
    if cleared:
        assert upgrade.index("DELETE FROM") < upgrade.index("add_column")


def test_a_column_its_data_fills_is_made_required_after_the_fill(
    tmp_path: Path,
) -> None:
    """``aegis_required_after_data`` (#2329): the generator added it
    nullable; the service's ``data_after`` fills it, then it is tightened."""
    spec = ServiceMigrationSpec(
        service_name="ai", description="ai", data_after="    fill_voices()\n"
    )

    upgrade = placed(
        tmp_path,
        "ai",
        "    op.add_column('voice_profile', sa.Column('voice', sa.String()))",
        head="aegis_required_after_data = [('voice_profile', None, 'voice')]\n",
        ai=spec,
    )

    assert upgrade.index("add_column") < upgrade.index("fill_voices()")
    tighten = upgrade.index("alter_column('voice', nullable=False)")
    assert upgrade.index("fill_voices()") < tighten
    assert "batch_alter_table('voice_profile', schema=None)" in upgrade


def test_a_row_a_key_points_at_is_written_before_the_key(tmp_path: Path) -> None:
    """``finance_auth_link`` carries the sentinel owner (``user`` id 0) that
    standalone rows point at once auth arrives. Postgres checks every row as
    it adds a key and refuses those (#1217); SQLite, which rebuilds the
    table, would not show it."""
    upgrade = placed(
        tmp_path,
        "finance_auth_link",
        """    with op.batch_alter_table("finance_account", schema=None) as batch_op:
        batch_op.create_foreign_key(
            "fk_finance_account_owner_user_id_user", "user", ["owner_user_id"], ["id"]
        )""",
    )

    assert upgrade.index("standalone@finance.local") < upgrade.index(
        "create_foreign_key"
    )
