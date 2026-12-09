"""How the assistant sounds, as rows the app changes.

Like the active model (``llm_active_selection``), a voice is table data:
switching or editing it takes effect on the next thing said, with no
``.env`` edit and no restart. ``.env`` only seeds the first profile. What a
call runs on is not the voice's: that is the call setup (``CallSetup``).
"""

from datetime import datetime

from sqlalchemy import JSON, Column
from sqlmodel import Field, SQLModel

from app.core.time import utcnow
from app.core.voice_settings import TTS_SPEED_MAX, TTS_SPEED_MIN, setting_default
from app.services.ai.models.voice.delivery import CHOICE_KEY


class VoiceProfile(SQLModel, table=True):
    """One named way of sounding; exactly one is active."""

    __tablename__ = "voice_profile"

    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(unique=True, index=True)
    is_active: bool = Field(default=False, index=True)
    # Her voice on each engine that speaks: a TTS provider's id
    # (``TTSProvider``) -> a voice id of that provider's. The call setup's
    # speaking provider, or a live engine's vendor, picks the one heard.
    voices: dict[str, str] = Field(default_factory=dict, sa_column=Column(JSON))
    tts_speed: float = Field(
        default=setting_default("TTS_SPEED"), ge=TTS_SPEED_MIN, le=TTS_SPEED_MAX
    )
    # How it says things (``domains/voice/delivery``): a style and a choice
    # of each dial, keys into their tables, and anything extra. With no
    # dial picked, its delivery is ``extra`` as written by hand.
    style: str | None = Field(
        default=None, foreign_key="voice_style.key", max_length=CHOICE_KEY
    )
    pace: str | None = Field(
        default=None, foreign_key="voice_pace.key", max_length=CHOICE_KEY
    )
    energy: str | None = Field(
        default=None, foreign_key="voice_energy.key", max_length=CHOICE_KEY
    )
    emotion: str | None = Field(
        default=None, foreign_key="voice_emotion.key", max_length=CHOICE_KEY
    )
    accent: str | None = Field(
        default=None, foreign_key="voice_accent.key", max_length=CHOICE_KEY
    )
    writes: str | None = Field(
        default=None, foreign_key="voice_writes.key", max_length=CHOICE_KEY
    )
    extra: str | None = None

    @property
    def picked(self) -> bool:
        """Whether its dials are picked (else its delivery, if any, is its
        text written by hand, ``extra``)."""
        return self.pace is not None

    @property
    def styled(self) -> bool:
        """Whether it says things a way of its own: choices picked, or its
        text written by hand."""
        return self.picked or bool(self.extra)

    updated_at: datetime = Field(default_factory=utcnow)
