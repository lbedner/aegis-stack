"""How terms are said: the rows are the list (``spoken``). Each change
loads them at once, so the next thing said in this process says it;
anything else loads them where it reads its voice (``profiles``)."""

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.time import utcnow
from app.services.ai.domains.voice import queries, spoken
from app.services.ai.models.voice import VoicePronunciation
from app.services.ai.models.voice.pronunciation import TERM_LENGTH

NEEDS_BOTH = "A term needs how it is said."
TOO_LONG = f"A term is at most {TERM_LENGTH} characters."


class PronunciationError(ValueError):
    """A pronunciation that cannot be saved."""


async def load(session: AsyncSession) -> None:
    """Put the rows to work as the whole list."""
    spoken.use(
        spoken.Pronunciation(term=row.term, say=row.say)
        for row in await queries.pronunciations(session)
    )


async def save(session: AsyncSession, term: str, say: str) -> None:
    """Say ``term`` as ``say`` from the next thing said: a new row, or the
    row already saved for that term changed."""
    term, say = term.strip(), say.strip()
    if not term or not say:
        raise PronunciationError(NEEDS_BOTH)
    if len(term) > TERM_LENGTH:
        raise PronunciationError(TOO_LONG)
    key = spoken.term_key(term)
    row = await queries.pronunciation_of(session, key)
    if row is None:
        row = VoicePronunciation(key=key, term=term, say=say)
    else:
        row.term, row.say, row.updated_at = term, say, utcnow()
    session.add(row)
    await session.commit()
    await load(session)


async def remove(session: AsyncSession, term: str) -> None:
    """Drop ``term``'s row: it is said as written."""
    row = await queries.pronunciation_of(session, spoken.term_key(term))
    if row is not None:
        await session.delete(row)
        await session.commit()
    await load(session)
