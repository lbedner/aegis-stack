"""Reads for the voice domain: which profiles exist, which is active, the
call setup, how terms are said and what each delivery choice says."""

from sqlalchemy import String, cast, delete as sa_delete, literal, null, union_all
from sqlalchemy.orm import selectinload
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.conversation import ConversationMessage
from app.services.ai.models.llm import LargeLanguageModel, LLMDeployment, LLMOrg
from app.services.ai.models.voice import (
    CallSetup,
    LiveEngine,
    UserVoiceChoice,
    VoiceAccent,
    VoiceClip,
    VoiceLine,
    VoiceProfile,
    VoicePronunciation,
    VoiceStyle,
)
from app.services.ai.models.voice.delivery import DIAL_TABLES


async def call_setup(session: AsyncSession) -> CallSetup | None:
    """The call setup (there is one), None before it is seeded."""
    return (await session.exec(select(CallSetup))).first()


async def all_profiles(session: AsyncSession) -> list[VoiceProfile]:
    """Every voice profile, by name."""
    return list(
        (
            await session.exec(select(VoiceProfile).order_by(col(VoiceProfile.name)))
        ).all()
    )


async def active_profile(session: AsyncSession) -> VoiceProfile | None:
    return (
        await session.exec(select(VoiceProfile).where(col(VoiceProfile.is_active)))
    ).first()


async def profile_named(session: AsyncSession, name: str) -> VoiceProfile | None:
    return (
        await session.exec(select(VoiceProfile).where(VoiceProfile.name == name))
    ).first()


async def any_profile(session: AsyncSession) -> bool:
    return (await session.exec(select(VoiceProfile.id))).first() is not None


async def pronunciations(session: AsyncSession) -> list[VoicePronunciation]:
    """Every saved pronunciation, by term."""
    return list(
        (
            await session.exec(
                select(VoicePronunciation).order_by(col(VoicePronunciation.key))
            )
        ).all()
    )


async def pronunciation_of(
    session: AsyncSession, key: str
) -> VoicePronunciation | None:
    return (
        await session.exec(
            select(VoicePronunciation).where(VoicePronunciation.key == key)
        )
    ).first()


async def engine_keys(session: AsyncSession) -> set[str]:
    return set((await session.exec(select(LiveEngine.key))).all())


async def engine_keyed(session: AsyncSession, key: str) -> LiveEngine | None:
    """The engine ``key`` names, if any."""
    found = await session.exec(select(LiveEngine).where(LiveEngine.key == key))
    return found.first()


async def enabled_engines(session: AsyncSession) -> list[LiveEngine]:
    """The engines on offer, in their order, each with its catalog model,
    the org that serves it and its deployments (what it can write)."""
    llm = selectinload(LiveEngine.llm)  # type: ignore[arg-type]
    return list(
        (
            await session.exec(
                select(LiveEngine)
                .where(col(LiveEngine.is_enabled))
                .order_by(col(LiveEngine.sort_order))
                .options(
                    llm.selectinload(LargeLanguageModel.served_by),  # type: ignore[arg-type]
                    llm.selectinload(LargeLanguageModel.deployments),  # type: ignore[arg-type]
                )
            )
        ).all()
    )


async def engine_for_model(session: AsyncSession, model_id: str) -> LiveEngine | None:
    """The engine on this catalog model, offered or not."""
    return (
        await session.exec(
            select(LiveEngine)
            .join(LargeLanguageModel, col(LiveEngine.llm_id) == LargeLanguageModel.id)
            .where(LargeLanguageModel.model_id == model_id)
        )
    ).first()


async def model_vendor(
    session: AsyncSession, model_id: str
) -> tuple[int, str, str, bool | None] | None:
    """A catalog model's id, the slug of the org that serves it, its mode
    ("realtime", "chat", ...) and whether it can call tools
    (``calls_tools``)."""
    row = (
        await session.exec(
            select(LargeLanguageModel, LLMOrg.slug, LLMDeployment)
            .join(LLMOrg, LargeLanguageModel.served_by_org_id == LLMOrg.id)
            .outerjoin(
                LLMDeployment,
                (col(LLMDeployment.llm_id) == LargeLanguageModel.id)
                & (LLMDeployment.org_id == LargeLanguageModel.served_by_org_id),
            )
            .where(LargeLanguageModel.model_id == model_id)
        )
    ).first()
    if row is None or row[0].id is None:
        return None
    model, slug, deployment = row
    return model.id, slug, model.mode, model.tools_with(deployment)


async def catalog_ids(session: AsyncSession, model_ids: list[str]) -> dict[str, int]:
    """Catalog row ids for these model ids; a model it lacks is absent."""
    rows = await session.exec(
        select(LargeLanguageModel.model_id, LargeLanguageModel.id).where(
            col(LargeLanguageModel.model_id).in_(model_ids)
        )
    )
    return {model_id: llm_id for model_id, llm_id in rows.all() if llm_id is not None}


async def first_word_waits(
    session: AsyncSession, model_id: str, limit: int
) -> list[int]:
    """How long callers waited for the first word back (ms), on the last
    ``limit`` timed call turns on ``model_id``, newest first."""
    meta = ConversationMessage.meta_data
    waited = meta["first_word_ms"].as_integer()  # type: ignore[index]
    rows = await session.exec(
        select(waited)
        .where(
            meta["model"].as_string() == model_id,  # type: ignore[index]
            waited.is_not(None),
        )
        .order_by(col(ConversationMessage.timestamp).desc())
        .limit(limit)
    )
    return [int(ms) for ms in rows.all()]


async def dial_choices(
    session: AsyncSession,
) -> tuple[dict[str, dict[str, str | None]], dict[str, str]]:
    """Each dial's choices, in order, as what each tells the model, and each
    accent's locale by its key (one with none left out): every dial's table
    in one read."""
    each = [
        select(
            literal(dial).label("dial"),
            table.key,
            table.text,
            table.sort_order,
            # Only an accent has a locale; typed, so every dial's union agrees.
            (
                col(VoiceAccent.locale) if table is VoiceAccent else cast(null(), String)
            ).label("locale"),
        )
        for dial, table in DIAL_TABLES.items()
    ]
    rows = await session.exec(union_all(*each).order_by("dial", "sort_order"))  # type: ignore[call-overload]
    choices: dict[str, dict[str, str | None]] = {dial: {} for dial in DIAL_TABLES}
    locales: dict[str, str] = {}
    for dial, key, text, _order, locale in rows.all():
        choices[dial][key] = text
        if locale:
            locales[key] = locale
    return choices, locales


async def voice_lines(session: AsyncSession) -> dict[str, str]:
    """What each line the app tells a voice model says, by its key."""
    found = await session.exec(select(VoiceLine.key, VoiceLine.text))
    return dict(found.all())


async def voice_styles(session: AsyncSession) -> list[VoiceStyle]:
    """The styles, in order."""
    found = await session.exec(select(VoiceStyle).order_by(col(VoiceStyle.sort_order)))
    return list(found.all())


async def clips(session: AsyncSession) -> list[VoiceClip]:
    """Every clip, by name."""
    return list(
        (await session.exec(select(VoiceClip).order_by(col(VoiceClip.name)))).all()
    )


async def profiles_on(session: AsyncSession, voice: str) -> list[str]:
    """The names of the profiles speaking ``voice``, by name."""
    return list(
        (
            await session.exec(
                select(VoiceProfile.name)
                .where(VoiceProfile.voice == voice)
                .order_by(col(VoiceProfile.name))
            )
        ).all()
    )


async def profiles_speaking(
    session: AsyncSession, prefix: str
) -> list[tuple[str, str]]:
    """Each profile whose voice starts ``prefix``: its voice and its name,
    by name."""
    return list(
        (
            await session.exec(
                select(VoiceProfile.voice, VoiceProfile.name)
                .where(col(VoiceProfile.voice).startswith(prefix))
                .order_by(col(VoiceProfile.name))
            )
        ).all()
    )


async def user_voice_choice(
    session: AsyncSession, owner_user_id: int
) -> UserVoiceChoice | None:
    """The saved voice choice row for ``owner_user_id``, if any."""
    return (
        await session.exec(
            select(UserVoiceChoice).where(
                UserVoiceChoice.owner_user_id == owner_user_id
            )
        )
    ).first()


async def user_voice_profile(
    session: AsyncSession, owner_user_id: int
) -> VoiceProfile | None:
    """The ``VoiceProfile`` chosen by ``owner_user_id``, if any."""
    return (
        await session.exec(
            select(VoiceProfile)
            .join(
                UserVoiceChoice,
                col(UserVoiceChoice.voice_profile_id) == VoiceProfile.id,
            )
            .where(UserVoiceChoice.owner_user_id == owner_user_id)
        )
    ).first()


async def drop_user_voice_choice(session: AsyncSession, owner_user_id: int) -> None:
    """Remove any saved voice choice for ``owner_user_id``."""
    await session.exec(
        sa_delete(UserVoiceChoice).where(
            col(UserVoiceChoice.owner_user_id) == owner_user_id
        )
    )


async def drop_user_voice_choices_for(session: AsyncSession, profile_id: int) -> None:
    """Remove every user voice choice naming ``profile_id``."""
    await session.exec(
        sa_delete(UserVoiceChoice).where(
            col(UserVoiceChoice.voice_profile_id) == profile_id
        )
    )
