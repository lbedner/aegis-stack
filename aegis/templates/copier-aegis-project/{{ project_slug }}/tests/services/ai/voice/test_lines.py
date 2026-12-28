"""The lines the app tells a voice model (``lines``): rows by name, seeded
once, the rows the text from then on."""

from sqlmodel import col, delete, select, update
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import seed
from app.core.config import settings
from app.services.ai.domains.voice import lines, profiles, spoken
from app.services.ai.domains.voice.delivery import Delivery, compose
from app.services.ai.domains.voice.lines import line
from app.services.ai.domains.voice.tts.realtime import reading
from app.services.ai.models.voice import VoiceLine


async def test_a_new_table_starts_with_the_seeds(
    async_db_session: AsyncSession,
) -> None:
    lines.use({})
    await profiles.active_settings(async_db_session, settings)

    assert {key: line(key) for key in lines.SEEDED} == lines.SEEDED


async def test_seeding_again_puts_back_only_what_is_missing(
    async_db_session: AsyncSession,
) -> None:
    db, key = async_db_session, col(VoiceLine.key)
    await db.exec(update(VoiceLine).where(key == "greeting").values(text="Mine."))
    await db.exec(delete(VoiceLine).where(key == "reader"))

    await (await db.connection()).run_sync(seed.SEEDED[VoiceLine.__tablename__])

    kept = dict((await db.exec(select(VoiceLine.key, VoiceLine.text))).all())
    assert kept == lines.SEEDED | {"greeting": "Mine."}


async def test_a_line_as_edited_is_what_is_said(
    async_db_session: AsyncSession,
) -> None:
    """The row, not the seed: an edit reaches the call, the reader and the
    pronunciation list once the rows are read."""
    for key, text in (
        ("greeting", "Hello from the row."),
        ("reader", "Read it as the row says."),
        ("pronunciation_header", "Say these so:"),
        ("delivery_pace", "Tempo: {text}."),
    ):
        await async_db_session.exec(
            update(VoiceLine).where(col(VoiceLine.key) == key).values(text=text)
        )
    await profiles.active_settings(async_db_session, settings)

    assert line("greeting") == "Hello from the row."
    assert reading("Hi.", None)["instructions"] == "Read it as the row says."
    assert spoken.pronunciation_instructions().startswith("Say these so:\n")
    assert "Tempo: Natural" in compose(Delivery(pace="natural"))


def test_a_line_with_no_row_says_its_seed() -> None:
    """A seed added after the table was made has no row: it is said as
    seeded, never missing mid-call."""
    lines.use({"greeting": "Hello from the row."})

    assert line("greeting") == "Hello from the row."
    assert line("end_call") == lines.SEEDED["end_call"]


def test_the_reader_follows_the_delivery() -> None:
    told = reading("Hi.", "Calm.")["instructions"]

    assert told == f"Calm.\n\n{line('reader')}"
