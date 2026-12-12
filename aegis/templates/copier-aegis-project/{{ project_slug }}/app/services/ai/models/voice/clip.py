"""A clip: a few seconds of speech and the words said in it, the voice a
clone on Qwen3-TTS Base is spoken in (``domains/voice/clips``). Its audio
is in object storage by content (``key``); a clip is a voice of its own
(``mlx_audio:clip:<id>``)."""

from datetime import datetime

from sqlmodel import Field, SQLModel

from app.core.time import utcnow


class VoiceClip(SQLModel, table=True):
    """One clip: its name, its audio's storage key, the words said in it,
    and where it came from (a voice's id, else "" for a file uploaded)."""

    __tablename__ = "voice_clip"

    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(max_length=100)
    key: str = Field(max_length=200)
    words: str = Field(max_length=2000)
    source: str = Field(default="", max_length=200)
    created_at: datetime = Field(default_factory=utcnow)
