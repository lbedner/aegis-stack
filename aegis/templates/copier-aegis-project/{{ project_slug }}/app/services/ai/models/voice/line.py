"""One line the app tells a voice model, by name; which lines, and their
seeds: ``domains/voice/lines``."""

from typing import Any

from sqlmodel import Field, SQLModel

from app.core.seed import seeded_on_create

LINE_KEY = 32


class VoiceLine(SQLModel, table=True):
    """One line the app tells a voice model, by name."""

    __tablename__ = "voice_line"

    key: str = Field(primary_key=True, max_length=LINE_KEY)
    text: str


def _seeds() -> list[dict[str, Any]]:
    from app.services.ai.domains.voice.lines import SEEDED

    return [{"key": key, "text": text} for key, text in SEEDED.items()]


# A new table starts with the seeds (``create_all``, or the ``ai_voice``
# revision that makes it).
seeded_on_create(VoiceLine.__table__, _seeds)
