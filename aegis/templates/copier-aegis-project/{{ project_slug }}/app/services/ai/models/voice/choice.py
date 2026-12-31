"""Each user's own voice choice, one row per person."""

from datetime import datetime

from sqlmodel import Field, SQLModel

from app.core.time import utcnow


class UserVoiceChoice(SQLModel, table=True):
    """Which voice profile one user of the app chose for themselves."""

    __tablename__ = "user_voice_choice"

    id: int | None = Field(default=None, primary_key=True)
    owner_user_id: int = Field(unique=True, index=True)
    voice_profile_id: int = Field(
        foreign_key="voice_profile.id", ondelete="CASCADE", index=True
    )
    updated_at: datetime = Field(default_factory=utcnow)
