"""Per-user voice preference: saved from the voices the operator offers
(``AI_USER_VOICES``), and resolved to isolated settings without touching
the shared ones.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings as app_settings
from app.core.db import get_async_session
from app.core.time import utcnow
from app.core.units import unit_of_work
from app.services.ai.domains.voice import call_setup, profiles, queries
from app.services.ai.models.voice import UserVoiceChoice, VoiceProfile


class SetVoiceResult(BaseModel):
    """Outcome of saving or clearing a user's own voice choice."""

    success: bool
    voice: str = ""
    message: str


async def get_user_voice(
    session: AsyncSession, owner_user_id: int, settings: Any | None = None
) -> VoiceProfile | None:
    """The voice profile ``owner_user_id`` chose, or None if unset or no
    longer on ``AI_USER_VOICES``."""
    active_settings = settings if settings is not None else app_settings
    if not active_settings.AI_USER_VOICES:
        return None
    profile = await queries.user_voice_profile(session, owner_user_id)
    if profile is None or profile.name not in active_settings.AI_USER_VOICES:
        return None
    return profile


async def set_user_voice(
    session: AsyncSession,
    owner_user_id: int,
    name: str | None,
    settings: Any | None = None,
) -> SetVoiceResult:
    """Save the voice profile ``name`` for ``owner_user_id``, or remove their
    choice when given None. Writes; the caller commits.

    Refuses a name not on ``AI_USER_VOICES`` or missing from ``voice_profile``
    with the reason, leaving any existing choice untouched.
    """
    active_settings = settings if settings is not None else app_settings
    if name is None:
        await queries.drop_user_voice_choice(session, owner_user_id)
        await session.flush()
        return SetVoiceResult(
            success=True, voice="", message="Your voice choice was removed."
        )
    if name not in active_settings.AI_USER_VOICES:
        return SetVoiceResult(
            success=False,
            voice=name,
            message=f"'{name}' is not one of the voices on offer.",
        )
    profile = await queries.profile_named(session, name)
    if profile is None or profile.id is None:
        return SetVoiceResult(
            success=False,
            voice=name,
            message=f"'{name}' is not a saved voice profile.",
        )
    choice = await queries.user_voice_choice(session, owner_user_id)
    if choice is None:
        choice = UserVoiceChoice(
            owner_user_id=owner_user_id, voice_profile_id=profile.id
        )
    else:
        choice.voice_profile_id = profile.id
        choice.updated_at = utcnow()
    session.add(choice)
    await session.flush()
    return SetVoiceResult(
        success=True, voice=profile.name, message=f"You now hear '{profile.name}'."
    )


async def voice_settings(
    session: AsyncSession,
    owner_user_id: int,
    settings: Any,
    *,
    engine: Any | None = None,
) -> Any | None:
    """An isolated copy of ``settings`` in ``owner_user_id``'s chosen voice,
    or None when they have no valid choice or ``engine`` cannot speak it
    (``call_setup.misfit``)."""
    profile = await get_user_voice(session, owner_user_id, settings)
    if profile is None:
        return None
    if engine is not None and call_setup.misfit(profile, engine):
        return None
    return profiles.settings_for(profile, settings)


@unit_of_work
async def settings_for_user(
    owner_user_id: int, settings: Any, *, engine: Any | None = None
) -> Any | None:
    """``voice_settings`` in a read-only session of its own."""
    if not settings.AI_USER_VOICES:
        return None
    async with get_async_session(read_only=True) as session:
        return await voice_settings(session, owner_user_id, settings, engine=engine)
