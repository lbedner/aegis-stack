"""LLM model management service.

Provides business logic for listing, viewing, and switching LLM models.
"""

from datetime import datetime

from pydantic import BaseModel
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.db import get_async_session
from app.core.log import logger
from app.core.units import unit_of_work
from app.services.ai.domains.llm import active_model, queries
from app.services.ai.domains.llm.catalog import LLMListResult as LLMListResult
from app.services.ai.domains.llm.catalog import list_models as list_models
from app.services.ai.domains.llm.provider_management import (
    provider_readiness,
    update_env_file,
    usable_providers,
)
from app.services.ai.models import AIProvider


class VendorListResult(BaseModel):
    """Result for a single vendor in list output."""

    name: str
    model_count: int


class ModalityListResult(BaseModel):
    """Result for a single modality in list output."""

    modality: str
    model_count: int


class CurrentLLMConfig(BaseModel):
    """Current LLM configuration from environment."""

    provider: str
    model: str
    temperature: float
    max_tokens: int
    # Whether the model has a catalog row at all. Distinct from the enrichment
    # fields below: an Ollama model is in the catalog but reports no context
    # window, and inferring "not synced" from a missing window tells the user
    # to re-run a sync that already worked.
    in_catalog: bool = False
    # Provenance: where the active value comes from. "override" means a
    # stored dashboard/CLI selection is shadowing .env; "env" means .env is
    # in charge. ``env_model`` is what .env would give, so a UI can say
    # exactly what a reset returns to.
    source: str = "env"
    override_updated_at: datetime | None = None
    env_model: str | None = None
    # Optional enrichment from catalog
    context_window: int | None = None
    input_price: float | None = None
    output_price: float | None = None
    modalities: list[str] | None = None


class SetModelResult(BaseModel):
    """Result of setting a new active model."""

    success: bool
    model_id: str
    vendor: str | None
    provider_updated: bool
    message: str
    # The provider the model needs, where its vendor names one.
    provider: str | None = None


class UserModel(BaseModel):
    """The model one user chose for their own chat turns."""

    model_id: str
    provider: AIProvider | None


class LLMDetails(BaseModel):
    """Full details for a single LLM model."""

    model_id: str
    title: str
    description: str
    vendor: str
    context_window: int
    streamable: bool
    enabled: bool
    released_on: str | None
    input_price: float | None
    output_price: float | None
    modalities: list[str]
    mode: str = "chat"


async def get_current_config() -> CurrentLLMConfig:
    """Get the LLM configuration that is actually in effect.

    ``.env`` is only the bootstrap default: a selection made with ``llm use``
    or from the dashboard is stored in the database and replayed into settings
    as each process boots. A fresh CLI process has not booted through that
    hook, so reading settings alone would report the .env value and call a
    model live that is not - which is exactly how "I already switched it" turns
    into an hour of confusion. Resolve the override first, then enrich from the
    catalog.

    Returns:
        CurrentLLMConfig with the effective settings and optional catalog
        enrichment
    """
    provider = settings.AI_PROVIDER
    model = settings.AI_MODEL

    source = "env"
    override_updated_at = None
    async with get_async_session() as session:
        override = await active_model.resolve_override(session)
        if override is not None:
            model = override.model_id
            provider = override.provider or provider
            source = "override"
            override_updated_at = override.updated_at

    # In a booted process settings.AI_MODEL already carries the override, so
    # the .env value has to come from the pre-override capture.
    env_model = active_model.env_default_model() or settings.AI_MODEL

    config = CurrentLLMConfig(
        provider=provider,
        model=model,
        temperature=settings.AI_TEMPERATURE,
        max_tokens=settings.AI_MAX_TOKENS,
        source=source,
        override_updated_at=override_updated_at,
        env_model=env_model,
    )

    # Try to enrich from catalog
    async with get_async_session() as session:
        model = await queries.llm_by_model_id(session, config.model)
        if model and model.id is not None:
            config.in_catalog = True
            config.context_window = model.context_window
            price = await queries.latest_price_for(session, model.id)
            if price:
                config.input_price = price.input_cost_per_token * 1_000_000
                config.output_price = price.output_cost_per_token * 1_000_000
            config.modalities = await queries.modalities_for(session, model.id)

    return config


async def _store_active_selection(
    *, model_id: str, provider: str | None, owner_user_id: int | None = None
) -> bool:
    """Write the selection to the catalog database. False if there isn't one.

    Returns False rather than raising when the table is absent (a stack whose
    AI backend is in-memory, or one whose migrations have not run), so the
    caller can fall back to the ``.env`` write.
    """
    try:
        async with get_async_session() as session:
            await active_model.set_active_override(
                session,
                model_id=model_id,
                provider=provider,
                owner_user_id=owner_user_id,
            )
            await session.commit()
    except Exception:
        logger.warning(
            "No catalog database for the active-model selection; falling back to .env",
            exc_info=True,
        )
        return False
    return True


async def clear_active_model() -> bool:
    """Remove the stored selection; the app answers from .env again.

    Applies live in this process (settings are restored from the values .env
    provided at boot); other processes pick it up at their next start, same
    as a switch. True when there was a row to remove.
    """
    try:
        async with get_async_session() as session:
            cleared = await active_model.clear_active_override(session, settings)
            await session.commit()
    except Exception:
        logger.warning("Could not clear the active-model selection", exc_info=True)
        return False
    return cleared


async def _not_callable(provider: str) -> str:
    """Why ``provider`` cannot answer yet, and what fixes it."""
    rows = await provider_readiness(settings)
    row = next(r for r in rows if r.provider.value == provider)
    if row.status == "not_installed":
        return (
            f"{row.label} is not installed. Add it with `ai add-provider {provider}`."
        )
    return f"{row.label} has no API key. Set {row.env_var} in .env first."


async def unusable_reason(vendor: str | None) -> str | None:
    """Why a model from ``vendor`` cannot answer here, or None when it can.

    A vendor that maps to no provider has nothing to call it with: its
    model name would go to whichever provider was active and fail.
    """
    if not vendor:
        return None
    provider = AIProvider.from_name(vendor)
    if provider is None:
        return f"No provider this app can call serves {vendor}'s models."
    if provider.value not in await usable_providers(settings):
        return await _not_callable(provider.value)
    return None


def _named_provider(model_id: str) -> tuple[str, str] | None:
    """``provider/model`` as the two, where the first is an ``AIProvider``."""
    name, _, model = model_id.partition("/")
    known = model and name.lower() in [p.value for p in AIProvider]
    return (name.lower(), model) if known else None


async def check_model(
    session: AsyncSession, model_id: str, *, by_provider: bool = False
) -> SetModelResult:
    """``model_id`` checked the way ``set_active_model`` checks it, with
    nothing saved: a chat model in the catalog, pulled into Ollama or, where
    ``by_provider``, named ``provider/model``, whose provider can be called."""
    note = ""
    model = await queries.llm_with_vendor(session, model_id)
    vendor_name = model.served_by.name if model and model.served_by else None
    if model is None and not (vendor_name := await _local_vendor(model_id)):
        if not by_provider or not (named := _named_provider(model_id)):
            return _refused(
                model_id,
                f"Model '{model_id}' not found in catalog. Name its provider "
                "(`llm use <provider>/<model>`), or run `llm sync`.",
            )
        vendor_name, model_id = named
        if not (model := await queries.llm_with_vendor(session, model_id)):
            note = ". It is not in the catalog: `llm sync` adds its cost once listed"
    if model and model.mode != "chat":
        # The active model answers chat; a voice kind cannot.
        return _refused(
            model_id,
            f"'{model_id}' is a {model.mode} model, not a chat model.",
            vendor=vendor_name,
        )
    # Only a vendor that resolves to a real AIProvider names one: a display
    # name like "LLM7.io" must become "public", never a bogus AI_PROVIDER
    # that would crash config loading on the next boot.
    resolved = AIProvider.from_name(vendor_name) if vendor_name else None
    provider = resolved.value if resolved is not None else None
    # A model whose provider cannot be called is refused: stored, it would
    # fail every answer after it until someone found the row.
    if why := await unusable_reason(vendor_name):
        return _refused(model_id, why, vendor=vendor_name)
    # A restart engine is started on it next: one too new for it is refused
    # here, where it was asked, not only in that engine's log.
    if why := await _restart_refusal(model_id, vendor_name):
        return _refused(model_id, why, vendor=vendor_name)
    return SetModelResult(
        success=True,
        model_id=model_id,
        vendor=vendor_name,
        provider_updated=provider is not None,
        message=note,
        provider=provider,
    )


def _refused(model_id: str, message: str, *, vendor: str | None = None) -> SetModelResult:
    return SetModelResult(
        success=False,
        model_id=model_id,
        vendor=vendor,
        provider_updated=False,
        message=message,
    )


async def _local_vendor(model_id: str) -> str | None:
    """The app's inference engine (its provider's name) when it serves
    ``model_id``, or can be started on it (a restart engine's host side
    does, ``inference.restart``)."""
    try:
        from app.components.inference import get_inference_engine

        engine = get_inference_engine()
        if engine.starts_on(model_id):
            return engine.NAME
        served = await engine.fetch_models()
        if any(m.model_id == model_id for m in served):
            return engine.NAME
    except Exception:
        pass  # no engine, or it is down: not found anywhere
    return None


async def _restart_refusal(model_id: str, vendor: str | None) -> str | None:
    """Why the app's restart engine cannot be started on ``model_id``, its
    own (catalogued or not): the installed release is too old for it."""
    try:
        from app.components.inference import get_inference_engine

        engine = get_inference_engine()
    except Exception:
        return None  # no inference component: nothing restarts
    if not engine.RESTARTS or vendor != engine.NAME:
        return None
    return await engine.cannot_serve(model_id)


async def set_active_model(model_id: str, force: bool = False) -> SetModelResult:
    """Set the active LLM model.

    Updates AI_MODEL in .env, and optionally AI_PROVIDER if the model
    belongs to a different vendor and current provider is not 'public'.

    Args:
        model_id: The model ID to set as active, or ``provider/model``
        force: Skip catalog validation and allow any model string

    Returns:
        SetModelResult indicating success/failure and what was changed
    """
    vendor_name: str | None = None
    provider_value: str | None = None
    note = ""
    if not force:
        async with get_async_session() as session:
            checked = await check_model(session, model_id, by_provider=True)
        if not checked.success:
            return checked
        model_id, note = checked.model_id, checked.message
        vendor_name, provider_value = checked.vendor, checked.provider

    updates: dict[str, str] = {"AI_MODEL": model_id}
    if provider_value:
        updates["AI_PROVIDER"] = provider_value
    provider_updated = provider_value is not None

    # Persist. With a catalog database the selection is a row, which every
    # process picks up at startup and this process picks up immediately -
    # no restart, no rewriting the operator's .env. Stacks without one
    # (ai_backend=memory) have nowhere to put it, so they keep writing .env
    # and take effect on the next boot.
    stored_in_db = await _store_active_selection(
        model_id=model_id, provider=provider_value
    )
    if stored_in_db:
        active_model.apply_to_settings(
            settings, model_id=model_id, provider=provider_value
        )
    else:
        update_env_file(updates)

    message = f"Switched to model '{model_id}'"
    if provider_updated:
        message += f" (provider changed to '{vendor_name}'){note}"

    return SetModelResult(
        success=True,
        model_id=model_id,
        vendor=vendor_name,
        provider_updated=provider_updated,
        message=message,
    )


async def set_user_model(
    session: AsyncSession, owner_user_id: int, model_id: str | None
) -> SetModelResult:
    """Save the model ``owner_user_id``'s own chat turns answer on, or, given
    None, remove their choice. Writes; the caller commits.

    Only a model on ``AI_USER_MODELS`` that ``check_model`` accepts is saved;
    a refusal says why and changes nothing. The install's model is left alone.
    The caller says who may choose: guests share one account, so none may.
    """
    if model_id is None:
        await active_model.clear_active_override(
            session, settings, owner_user_id=owner_user_id
        )
        return SetModelResult(
            success=True,
            model_id="",
            vendor=None,
            provider_updated=False,
            message="Your model choice was removed.",
        )
    if model_id not in settings.AI_USER_MODELS:
        return _refused(model_id, f"'{model_id}' is not one of the models on offer.")
    checked = await check_model(session, model_id)
    if not checked.success:
        return checked
    await active_model.set_active_override(
        session,
        model_id=model_id,
        provider=checked.provider,
        owner_user_id=owner_user_id,
    )
    return checked.model_copy(update={"message": f"You now chat with '{model_id}'."})


async def get_user_model(session: AsyncSession, owner_user_id: int) -> UserModel | None:
    """The model ``owner_user_id`` chose, or None: no choice, or one that has
    since left ``AI_USER_MODELS``."""
    chosen = await active_model.get_active_override(
        session, owner_user_id=owner_user_id
    )
    if chosen is None or chosen.model_id not in settings.AI_USER_MODELS:
        return None
    provider = AIProvider.from_name(chosen.provider) if chosen.provider else None
    return UserModel(model_id=chosen.model_id, provider=provider)


@unit_of_work
async def turns_user_model(owner_user_id: int) -> UserModel | None:
    """``get_user_model`` for a chat turn, which holds no session."""
    if not settings.AI_USER_MODELS:
        return None
    async with get_async_session(read_only=True) as session:
        return await get_user_model(session, owner_user_id)


async def get_model_info(model_id: str) -> LLMDetails | None:
    """Get full details for a specific LLM model.

    Args:
        model_id: The model ID to look up

    Returns:
        LLMDetails with full model information, or None if not found
    """
    async with get_async_session() as session:
        model = await queries.llm_with_vendor(session, model_id)
        if not model or model.id is None:
            return None
        price = await queries.latest_price_for(session, model.id)
        modalities = await queries.modalities_for(session, model.id)

        return LLMDetails(
            model_id=model.model_id,
            title=model.title,
            description=model.description,
            vendor=model.served_by.name if model.served_by else "Unknown",
            context_window=model.context_window,
            streamable=model.streamable,
            enabled=model.enabled,
            released_on=model.released_on.isoformat() if model.released_on else None,
            input_price=price.input_cost_per_token * 1_000_000 if price else None,
            output_price=price.output_cost_per_token * 1_000_000 if price else None,
            modalities=modalities,
            mode=model.mode,
        )


async def list_vendors(session: AsyncSession | None = None) -> list[VendorListResult]:
    """List all LLM vendors with their model counts, alphabetically.

    A caller inside a request passes its session: on SQLite a second
    session waits behind the request's write lock and fails.
    """
    if session is None:
        async with get_async_session() as owned:
            counts = await queries.vendor_model_counts(owned)
    else:
        counts = await queries.vendor_model_counts(session)
    return [VendorListResult(name=name, model_count=count) for name, count in counts]


async def list_modalities(
    session: AsyncSession | None = None,
) -> list[ModalityListResult]:
    """List all modalities with their model counts, alphabetically (a
    session as for ``list_vendors``)."""
    if session is None:
        async with get_async_session() as owned:
            counts = await queries.modality_model_counts(owned)
    else:
        counts = await queries.modality_model_counts(session)
    return [
        ModalityListResult(modality=str(mod), model_count=count)
        for mod, count in counts
    ]
