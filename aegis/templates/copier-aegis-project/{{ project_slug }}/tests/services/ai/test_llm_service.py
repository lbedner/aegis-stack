"""The model catalog as it is listed and read, and the active model as it is
set, over a catalog of a few models."""

from datetime import date, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.time import utcnow
from app.services.ai.domains.llm import active_model, catalog, llm_service
from app.services.ai.domains.llm.llm_service import (
    get_current_config,
    get_model_info,
    list_modalities,
    list_models,
    list_vendors,
    set_active_model,
)
from app.services.ai.models import AIProvider
from app.services.ai.models.llm import (
    Direction,
    LargeLanguageModel,
    LLMDeployment,
    LLMModality,
    LLMOrg,
    LLMPrice,
    Modality,
)
from tests._session import opens

SONNET, OPUS = "claude-sonnet-4", "claude-opus-4"
OMNI, TURBO, VOICE = "gpt-4o", "gpt-3.5-turbo", "gpt-realtime"
UNSERVED = "meta/some-model"  # its vendor is none of the providers

MODELS: dict[str, tuple[str, dict[str, Any]]] = {
    SONNET: ("anthropic", {"released_on": datetime(2025, 5, 14)}),
    OPUS: ("anthropic", {"released_on": datetime(2025, 5, 14)}),
    OMNI: (
        "openai",
        {
            "title": "Omni",
            "description": "Sees and reads",
            "context_window": 128000,
            "released_on": datetime(2024, 5, 13),
        },
    ),
    TURBO: ("openai", {"enabled": False}),
    VOICE: ("openai", {"mode": "realtime"}),
    UNSERVED: ("meta", {}),
}


@pytest.fixture(autouse=True)
def opened(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> list[AsyncSession]:
    """Each session the catalog opened: the test's own."""
    sessions: list[AsyncSession] = []

    def open_one(read_only: bool = False) -> Any:
        sessions.append(async_db_session)
        return opens(async_db_session)(read_only=read_only)

    for module in (catalog, llm_service):
        monkeypatch.setattr(module, "get_async_session", open_one)
    return sessions


@pytest.fixture
async def models(async_db_session: AsyncSession) -> dict[str, LargeLanguageModel]:
    """``MODELS`` by id, a vendor with none, and what is known of ``OMNI``."""
    db = async_db_session
    orgs = {
        name: LLMOrg(slug=name, name=name)
        for name in ("anthropic", "bare", "meta", "openai")
    }
    db.add_all(orgs.values())
    await db.flush()
    models = {
        model_id: LargeLanguageModel(
            **{"title": model_id, **fields},
            model_id=model_id,
            served_by_org_id=orgs[vendor].id,
        )
        for model_id, (vendor, fields) in MODELS.items()
    }
    db.add_all(models.values())
    await db.flush()
    omni, sonnet = models[OMNI], models[SONNET]
    read, written = Direction.INPUT, Direction.OUTPUT
    db.add_all(
        [
            LLMPrice(
                llm_id=omni.id,
                org_id=omni.served_by_org_id,
                input_cost_per_token=0.000005,
                output_cost_per_token=0.000015,
                effective_date=utcnow(),
            ),
            LLMModality(llm_id=omni.id, modality=Modality.IMAGE, direction=read),
            *(
                LLMModality(llm_id=model.id, modality=Modality.TEXT, direction=way)
                for model in (omni, sonnet)
                for way in (read, written)
            ),
        ]
    )
    await db.commit()
    db.expunge_all()  # read back as the database has them
    return models


async def test_an_empty_catalog_lists_nothing() -> None:
    assert await list_vendors() == []
    assert await list_modalities() == []
    assert await list_models(pattern="test") == []


@pytest.mark.usefixtures("models")
class TestListings:
    async def test_vendors_by_name_with_the_chat_models_they_serve(self) -> None:
        assert [(v.name, v.model_count) for v in await list_vendors()] == [
            ("anthropic", 2),
            ("bare", 0),
            ("meta", 1),
            ("openai", 2),
        ]

    async def test_modalities_count_a_model_once(self) -> None:
        assert [(m.modality, m.model_count) for m in await list_modalities()] == [
            ("image", 1),
            ("text", 2),
        ]

    @pytest.mark.parametrize(
        ("asked", "listed"),
        [
            # Newest first, then by id; a pattern is looked for in both names.
            ({"pattern": "claude"}, [OPUS, SONNET]),
            ({"pattern": "omni"}, [OMNI]),
            ({"modality": Modality.IMAGE}, [OMNI]),
            ({"vendor": "anthropic", "limit": 1}, [OPUS]),
            # A disabled model is listed when asked for, a voice one too: no
            # chat picker offers it.
            ({"vendor": "openai"}, [OMNI]),
            ({"vendor": "openai", "include_disabled": True}, [OMNI, TURBO]),
            ({"pattern": "gpt", "mode": None}, [OMNI, VOICE]),
            ({"pattern": "gpt", "modes": ["realtime", "audio_speech"]}, [VOICE]),
            # The picker's way: the limit is each vendor's, so one large
            # catalog cannot crowd the others out, and a name is exact: an
            # install keyed for "open" must not pull "openai".
            ({"vendors": ["anthropic", "openai"], "limit": 1}, [OPUS, OMNI]),
            ({"vendors": ["open"]}, []),
            # An undated model has no date to compare.
            (
                {"released_after": date(2025, 5, 14), "include_disabled": True},
                [OPUS, SONNET],
            ),
        ],
    )
    async def test_the_models_asked_for_are_listed_in_one_session(
        self, opened: list[AsyncSession], asked: dict[str, Any], listed: list[str]
    ) -> None:
        assert [m.model_id for m in await list_models(**asked)] == listed
        assert len(opened) == 1

    async def test_a_model_is_listed_with_its_price_and_whether_it_calls_tools(
        self, async_db_session: AsyncSession, models: dict[str, LargeLanguageModel]
    ) -> None:
        """A cloud model's tool use is its serving org's deployment's (the
        cloud catalog's sync); a local engine says it on the model itself.
        Read as unknown, no cloud model could think on a call (2026-11-25)."""
        omni = models[OMNI]
        async_db_session.add(
            LLMDeployment(
                llm_id=omni.id, org_id=omni.served_by_org_id, function_calling=True
            )
        )
        await async_db_session.commit()

        [listed] = await list_models(pattern=OMNI)

        assert (listed.vendor, listed.supports_tools) == ("openai", True)
        # USD per million tokens
        assert (listed.input_price, listed.output_price) == (5.0, 15.0)


@pytest.mark.usefixtures("models")
class TestOneModel:
    async def test_its_details(self) -> None:
        details = await get_model_info(OMNI)

        assert details is not None
        assert details.model_dump() == {
            "model_id": OMNI,
            "title": "Omni",
            "description": "Sees and reads",
            "vendor": "openai",
            "context_window": 128000,
            "streamable": True,
            "enabled": True,
            "released_on": "2024-05-13T00:00:00",
            "input_price": 5.0,
            "output_price": 15.0,
            "modalities": ["image", "text"],
            "mode": "chat",
        }

    async def test_one_without_a_price_says_none(self) -> None:
        details = await get_model_info(TURBO)

        assert details is not None
        assert (details.input_price, details.output_price) == (None, None)

    async def test_one_not_in_the_catalog_is_none(self) -> None:
        assert await get_model_info("nonexistent-model") is None

    @pytest.mark.parametrize(
        ("model", "known"),
        [
            (OMNI, (True, 128000, 5.0, 15.0, ["image", "text"])),
            ("unknown-model", (False, None, None, None, None)),
        ],
    )
    async def test_the_one_in_effect_is_told_with_what_the_catalog_knows(
        self, monkeypatch: pytest.MonkeyPatch, model: str, known: tuple[Any, ...]
    ) -> None:
        for name, value in {
            "PROVIDER": "openai",
            "MODEL": model,
            "TEMPERATURE": 0.5,
            "MAX_TOKENS": 2000,
        }.items():
            monkeypatch.setattr(settings, f"AI_{name}", value)

        now = await get_current_config()

        assert (now.provider, now.model, now.source) == ("openai", model, "env")
        assert (now.temperature, now.max_tokens) == (0.5, 2000)
        assert (
            now.in_catalog,
            now.context_window,
            now.input_price,
            now.output_price,
            now.modalities,
        ) == known


@pytest.mark.usefixtures("models")
class TestSetActiveModel:
    @pytest.fixture(autouse=True)
    def usable(self, monkeypatch: pytest.MonkeyPatch) -> list[str]:
        """The providers with a key: every one, unless a test says otherwise."""
        usable = [p.value for p in AIProvider]

        async def usable_providers(_settings: Any) -> list[str]:
            return usable

        monkeypatch.setattr(llm_service, "usable_providers", usable_providers)
        return usable

    @pytest.fixture(autouse=True)
    def env_file(self, monkeypatch: pytest.MonkeyPatch) -> MagicMock:
        """What is written to ``.env``, with the live settings put back."""
        monkeypatch.setattr(settings, "AI_MODEL", "from-env")
        monkeypatch.setattr(settings, "AI_PROVIDER", "public")
        written = MagicMock()
        monkeypatch.setattr(llm_service, "update_env_file", written)
        return written

    async def _in_effect(self, db: AsyncSession) -> tuple[str, str | None] | None:
        """The stored selection, which the live settings follow."""
        stored = await active_model.resolve_override(db)
        if stored is None:
            assert settings.AI_MODEL == "from-env"
            return None
        assert settings.AI_MODEL == stored.model_id
        assert settings.AI_PROVIDER == (stored.provider or "public")
        return stored.model_id, stored.provider

    @pytest.mark.parametrize(
        ("model", "vendor"), [(SONNET, "anthropic"), (OMNI, "openai")]
    )
    async def test_a_model_is_set_with_its_vendors_provider(
        self,
        async_db_session: AsyncSession,
        env_file: MagicMock,
        model: str,
        vendor: str,
    ) -> None:
        result = await set_active_model(model)

        assert result.success, result.message
        assert (result.model_id, result.vendor) == (model, vendor)
        assert result.provider_updated is True
        assert await self._in_effect(async_db_session) == (model, vendor)
        env_file.assert_not_called()

    async def test_with_nowhere_to_store_it_the_env_file_is_written(
        self, monkeypatch: pytest.MonkeyPatch, env_file: MagicMock
    ) -> None:
        async def no_table(*_args: Any, **_kwargs: Any) -> None:
            raise RuntimeError("no such table: llm_active_selection")

        monkeypatch.setattr(active_model, "set_active_override", no_table)

        result = await set_active_model(OMNI)

        assert result.success is True
        env_file.assert_called_once_with({"AI_MODEL": OMNI, "AI_PROVIDER": "openai"})

    @pytest.mark.parametrize(
        ("model", "keyed", "said"),
        [
            # The active model answers chat.
            (VOICE, True, "realtime"),
            # Both ways on.
            ("nonexistent-model", True, "`llm use <provider>/<model>`"),
            ("nonexistent-model", True, "`llm sync`"),
            # The name before the slash is no provider, or nothing follows it.
            ("nobody/some-model", True, "not found in catalog"),
            ("anthropic/", True, "not found in catalog"),
            # Set, its name went to whichever provider was active and every
            # answer 404ed.
            (UNSERVED, True, "meta"),
            # Names what to fix: every answer after it would fail.
            (SONNET, False, "Anthropic"),
        ],
    )
    async def test_a_model_that_cannot_answer_is_refused(
        self,
        async_db_session: AsyncSession,
        usable: list[str],
        env_file: MagicMock,
        model: str,
        keyed: bool,
        said: str,
    ) -> None:
        if not keyed:
            usable.clear()

        result = await set_active_model(model)

        assert result.success is False
        assert said in result.message
        assert await self._in_effect(async_db_session) is None
        env_file.assert_not_called()

    @pytest.mark.parametrize(
        ("asked", "model", "provider"),
        [
            ("anthropic/claude-made-up", "claude-made-up", "anthropic"),
            ("Anthropic/claude-made-up", "claude-made-up", "anthropic"),
            # Only the first slash parts the two.
            ("openrouter/deepseek/x", "deepseek/x", "openrouter"),
        ],
    )
    async def test_a_model_the_catalog_lacks_is_set_on_the_provider_it_names(
        self,
        async_db_session: AsyncSession,
        asked: str,
        model: str,
        provider: str,
    ) -> None:
        result = await set_active_model(asked)

        assert result.success, result.message
        assert (result.model_id, result.vendor) == (model, provider)
        assert await self._in_effect(async_db_session) == (model, provider)
        assert "not in the catalog" in result.message
        assert "llm sync" in result.message

    async def test_a_catalog_model_named_with_its_provider_is_that_model(
        self, async_db_session: AsyncSession
    ) -> None:
        result = await set_active_model(f"anthropic/{SONNET}")

        assert result.success, result.message
        assert await self._in_effect(async_db_session) == (SONNET, "anthropic")
        assert "not in the catalog" not in result.message

    async def test_an_id_with_a_slash_in_the_catalog_is_not_parted(
        self, async_db_session: AsyncSession
    ) -> None:
        vendor = LLMOrg(slug="openrouter", name="openrouter")
        async_db_session.add(vendor)
        await async_db_session.flush()
        async_db_session.add(
            LargeLanguageModel(
                model_id="anthropic/claude-routed",
                title="Routed",
                served_by_org_id=vendor.id,
            )
        )
        await async_db_session.flush()

        checked = await llm_service.check_model(
            async_db_session, "anthropic/claude-routed", by_provider=True
        )

        assert (checked.model_id, checked.vendor) == (
            "anthropic/claude-routed",
            "openrouter",
        )

    @pytest.mark.parametrize(
        ("asked", "said"),
        [
            ("anthropic/claude-made-up", "Anthropic"),
            (f"openai/{VOICE}", "realtime"),
        ],
    )
    async def test_a_named_provider_is_checked_as_the_catalogs_is(
        self,
        async_db_session: AsyncSession,
        usable: list[str],
        asked: str,
        said: str,
    ) -> None:
        usable.clear()

        result = await set_active_model(asked)

        assert result.success is False
        assert said in result.message
        assert await self._in_effect(async_db_session) is None

    async def test_what_needs_a_catalog_row_still_refuses_one_without(
        self, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An agent's pinned model, a run's, and a user's own."""
        asked = "anthropic/claude-made-up"
        monkeypatch.setattr(settings, "AI_USER_MODELS", [asked])

        checked = await llm_service.check_model(async_db_session, asked)
        chosen = await llm_service.set_user_model(async_db_session, 1, asked)

        assert (checked.success, chosen.success) == (False, False)
        assert "not found in catalog" in chosen.message

    @pytest.mark.parametrize("model", ["custom-model", UNSERVED, SONNET])
    async def test_force_sets_it_anyway_and_leaves_the_provider(
        self, async_db_session: AsyncSession, usable: list[str], model: str
    ) -> None:
        usable.clear()

        result = await set_active_model(model, force=True)

        assert result.success is True
        assert (result.model_id, result.provider_updated) == (model, False)
        assert await self._in_effect(async_db_session) == (model, None)

    async def test_a_served_model_not_yet_catalogued_is_the_engines(
        self, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A model the inference engine serves but the catalog has not synced
        is set under that engine's provider, whichever engine it is."""
        inference = pytest.importorskip("app.components.inference")

        async def served() -> list[Any]:
            return [SimpleNamespace(model_id="qwen3:1.7b")]

        engine = SimpleNamespace(
            NAME="llamacpp",
            RESTARTS=False,
            starts_on=lambda m: False,
            fetch_models=served,
        )
        monkeypatch.setattr(inference, "get_inference_engine", lambda: engine)

        result = await set_active_model("qwen3:1.7b")

        assert result.success is True, result.message
        assert await self._in_effect(async_db_session) == ("qwen3:1.7b", "llamacpp")

    @pytest.mark.parametrize(
        ("model", "refusal"),
        [
            ("owner/Unpulled-4bit", None),
            # Catalogued (synced once served) or not.
            ("owner/Newer-4bit", "needs a newer Splash"),
            ("owner/Newer-Synced-4bit", "needs a newer Splash"),
            ("unpulled", "not found in catalog"),
        ],
    )
    async def test_a_restart_engine_takes_a_model_before_it_serves_it(
        self,
        async_db_session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
        model: str,
        refusal: str | None,
    ) -> None:
        """Splash serves only the model it was started on, so the one asked
        for is not served yet: a repo it can start on is set under it (its
        host side restarts it there), one the installed Splash is too old
        for is refused here, and a name that is no repo is not found."""
        inference = pytest.importorskip("app.components.inference")
        from app.components.inference.splash import SplashEngine
        from tests.services.ai._catalog import listed

        await listed(async_db_session, "owner/Newer-Synced-4bit", served_by="splash")

        async def refuses(cls: type[SplashEngine], model: str) -> str | None:
            return "needs a newer Splash" if "Newer" in model else None

        monkeypatch.setattr(SplashEngine, "cannot_serve", classmethod(refuses))
        engine = SplashEngine("http://127.0.0.1:9")
        monkeypatch.setattr(inference, "get_inference_engine", lambda: engine)

        result = await set_active_model(model)

        assert result.success is (refusal is None), result.message
        assert (refusal or "") in result.message
        stored = None if refusal else (model, "splash")
        assert await self._in_effect(async_db_session) == stored


async def test_a_restart_engines_selection_outranks_its_env_model(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What Splash's host side starts it on: the stored selection where it
    is Splash's, else SPLASH_MODEL, a reset or another provider's included."""
    pytest.importorskip("app.components.inference")
    from app.components.inference import restart
    from app.components.inference.splash import SplashEngine

    async def wanted() -> str:
        return await restart.wanted_model(SplashEngine, async_db_session)

    monkeypatch.setattr(settings, "SPLASH_MODEL", "owner/From-Env-4bit")
    assert await wanted() == "owner/From-Env-4bit"

    await active_model.set_active_override(
        async_db_session, model_id="owner/Chosen-4bit", provider="splash"
    )
    assert await wanted() == "owner/Chosen-4bit"

    await active_model.set_active_override(
        async_db_session, model_id="gpt-9", provider="openai"
    )
    assert await wanted() == "owner/From-Env-4bit"

    await active_model.set_active_override(
        async_db_session, model_id="owner/Chosen-4bit", provider="splash"
    )
    await active_model.clear_active_override(async_db_session, settings)
    assert await wanted() == "owner/From-Env-4bit"
