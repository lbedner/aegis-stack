"""How a term is said: the one list every voice says, as rows
(``domains/voice/spoken``). A new table starts with the stack's own names
(``spoken.SEEDED``); after that the rows are edited, never refreshed."""

from datetime import datetime
from typing import Any

from sqlmodel import Field, SQLModel

from app.core.seed import seeded_on_create
from app.core.time import utcnow

TERM_LENGTH = 100


class VoicePronunciation(SQLModel, table=True):
    """One term and how every voice says it, one row per ``key``
    (``spoken.term_key``)."""

    __tablename__ = "voice_pronunciation"

    id: int | None = Field(default=None, primary_key=True)
    key: str = Field(unique=True, index=True, max_length=TERM_LENGTH)
    term: str = Field(max_length=TERM_LENGTH)
    say: str = Field(max_length=200)
    updated_at: datetime = Field(default_factory=utcnow)


def _seeds() -> list[dict[str, Any]]:
    from app.services.ai.domains.voice.spoken import SEEDED

    now = utcnow()
    return [
        {"key": said.key, "term": said.term, "say": said.say, "updated_at": now}
        for said in SEEDED
    ]


# Each seed (``spoken.SEEDED``) whose term has no row yet; a row already
# there, an edit, is kept. When the table is made and once in the
# ``ai_voice`` revision that makes the rows the list, never at boot.
seeded_on_create(VoicePronunciation.__table__, _seeds)
