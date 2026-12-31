"""Tests for the runtime active-model override.

The catalog UI and the ``llm use`` CLI both switch models by writing this
override, so it is the source of truth at runtime and ``.env`` is only the
bootstrap default. The override has to take effect without a restart, which
is what these tests pin.
"""

from types import SimpleNamespace
from typing import Any

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings as app_settings
from app.services.ai.domains.chat.agent_loader import AgentConfig
from app.services.ai.domains.llm import active_model, llm_service, providers
from app.services.ai.domains.llm.config import get_ai_config
from app.services.ai.models import AIProvider, Conversation
from app.services.ai.service import AIService, get_user_model, set_user_model
import app.services.ai.service.chat as chat_module
from tests._session import opens
from tests.services.ai._agents import agent_config
from tests.services.ai._catalog import listed


class _Settings:
    """A stand-in for the settings singleton (only what config reads)."""

    def __init__(self) -> None:
        self.AI_ENABLED = True
        self.AI_PROVIDER = "public"
        self.AI_MODEL = "auto"
        self.AI_TEMPERATURE = 0.7
        self.AI_MAX_TOKENS = 1000


async def _pick(
    db: AsyncSession,
    model_id: str,
    provider: str = "openai",
    owner_user_id: int | None = None,
) -> None:
    await active_model.set_active_override(
        db, model_id=model_id, provider=provider, owner_user_id=owner_user_id
    )
    await db.commit()


async def _picks(db: AsyncSession) -> set[tuple[str, str | None, int | None]]:
    rows = await active_model.list_overrides(db)
    picks = {(row.model_id, row.provider, row.owner_user_id) for row in rows}
    assert len(picks) == len(rows)
    return picks


class TestOverrideStorage:
    """One pick each: the install's (no owner, the only one a stack without
    sign-in writes) and each user's own."""

    async def test_absent_by_default(self, async_db_session: AsyncSession) -> None:
        assert await active_model.get_active_override(async_db_session) is None

    @pytest.mark.parametrize("owner", [None, 7])
    async def test_switching_replaces_rather_than_appends(
        self, async_db_session: AsyncSession, owner: int | None
    ) -> None:
        """One active model at a time, however many times you switch."""
        await _pick(async_db_session, "gpt-4.1", owner_user_id=owner)
        await _pick(async_db_session, "llama3.1", "ollama", owner_user_id=owner)

        assert await _picks(async_db_session) == {("llama3.1", "ollama", owner)}

    async def test_owners_do_not_clobber_each_other(
        self, async_db_session: AsyncSession
    ) -> None:
        await _pick(async_db_session, "gpt-4.1")
        await _pick(async_db_session, "claude-sonnet-4", "anthropic", owner_user_id=7)

        assert await _picks(async_db_session) == {
            ("gpt-4.1", "openai", None),
            ("claude-sonnet-4", "anthropic", 7),
        }
        default = await active_model.get_active_override(async_db_session)
        owned = await active_model.get_active_override(
            async_db_session, owner_user_id=7
        )
        assert default is not None and default.model_id == "gpt-4.1"
        assert owned is not None and owned.model_id == "claude-sonnet-4"

    async def test_an_owner_without_a_row_falls_back_to_the_default(
        self, async_db_session: AsyncSession
    ) -> None:
        """Resolution order: the user's row, then the install-wide one."""
        await _pick(async_db_session, "gpt-4.1")

        resolved = await active_model.resolve_override(
            async_db_session, owner_user_id=99
        )
        assert resolved is not None
        assert (resolved.model_id, resolved.owner_user_id) == ("gpt-4.1", None)


class TestSettingsApplication:
    @pytest.mark.parametrize(
        ("provider", "runs_on"), [("openai", "openai"), (None, "anthropic")]
    )
    def test_a_pick_is_in_the_live_settings_and_the_config_read_from_them(
        self, provider: str | None, runs_on: str
    ) -> None:
        """No restart, no .env rewrite; a model with no provider (an
        Ollama-only or catalog-less one) leaves the provider as it was."""
        settings = _Settings()
        settings.AI_PROVIDER = "anthropic"

        active_model.apply_to_settings(settings, model_id="a-model", provider=provider)

        assert (settings.AI_MODEL, settings.AI_PROVIDER) == ("a-model", runs_on)
        config = get_ai_config(settings)
        assert (config.model, config.provider.value) == ("a-model", runs_on)

    async def test_load_into_settings_applies_the_stored_override(
        self, async_db_session: AsyncSession
    ) -> None:
        """What the startup hook does, so a restart keeps the choice."""
        await _pick(async_db_session, "gpt-4.1")

        settings = _Settings()
        applied = await active_model.load_into_settings(async_db_session, settings)
        assert applied is True
        assert (settings.AI_MODEL, settings.AI_PROVIDER) == ("gpt-4.1", "openai")

    async def test_load_into_settings_is_a_noop_without_an_override(
        self, async_db_session: AsyncSession
    ) -> None:
        settings = _Settings()
        applied = await active_model.load_into_settings(async_db_session, settings)
        assert applied is False
        assert (settings.AI_MODEL, settings.AI_PROVIDER) == ("auto", "public")

    async def test_adopting_the_selection_takes_no_write_lock(
        self, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """It only reads, and runs often: opened as a writer it took the
        write lock for that read, and a blocking session on the same loop
        waiting for that lock kept every process out for the whole busy
        timeout."""
        asked: list[dict[str, bool]] = []
        opener = opens(async_db_session)

        def get_async_session(**how: bool) -> Any:
            asked.append(how)
            return opener(**how)

        monkeypatch.setattr("app.core.db.get_async_session", get_async_session)
        await active_model.sync_from_db(_Settings())
        assert asked == [{"read_only": True}]


class TestClearOverride:
    """Clearing hands control back to .env, live, without a restart.

    The inverse path has to exist: a stored row otherwise shadows every
    later .env edit, and "I rebuilt and it still shows the old model" is
    exactly the confusion that costs an hour.
    """

    async def test_clear_deletes_the_row_and_restores_env_values(
        self, async_db_session: AsyncSession
    ) -> None:
        settings = _Settings()
        await _pick(async_db_session, "qwen2.5-coder:32b", "ollama")
        # Boot: the startup hook captures .env before applying the override.
        await active_model.load_into_settings(async_db_session, settings)
        assert settings.AI_MODEL == "qwen2.5-coder:32b"

        cleared = await active_model.clear_active_override(async_db_session, settings)
        await async_db_session.commit()

        assert cleared is True
        assert await active_model.get_active_override(async_db_session) is None
        assert (settings.AI_MODEL, settings.AI_PROVIDER) == ("auto", "public")

    async def test_a_selection_cleared_elsewhere_hands_back_to_env(
        self, async_db_session: AsyncSession
    ) -> None:
        """Cleared by another process (``llm clear``), this one reads no row:
        it answers from .env again, not the pick it had, which would keep
        it on that pick's engine too (``inference_engine_class``)."""
        settings = _Settings()
        await _pick(async_db_session, "qwen4-gguf", "llamacpp")
        await active_model.load_into_settings(async_db_session, settings)
        await active_model.clear_active_override(async_db_session, _Settings())

        assert (
            await active_model.load_into_settings(async_db_session, settings) is False
        )
        assert (settings.AI_MODEL, settings.AI_PROVIDER) == ("auto", "public")

    async def test_clear_without_a_row_is_a_quiet_noop(
        self, async_db_session: AsyncSession
    ) -> None:
        settings = _Settings()
        cleared = await active_model.clear_active_override(async_db_session, settings)
        assert cleared is False
        assert (settings.AI_MODEL, settings.AI_PROVIDER) == ("auto", "public")

    async def test_env_capture_survives_repeated_switches(
        self, async_db_session: AsyncSession
    ) -> None:
        """However many models were tried, reset lands on the .env value."""
        settings = _Settings()
        for model_id in ("gpt-oss:20b", "qwen3:30b-a3b"):
            active_model.apply_to_settings(
                settings, model_id=model_id, provider="ollama"
            )
            await _pick(async_db_session, model_id, "ollama")
        assert settings.AI_MODEL == "qwen3:30b-a3b"

        await active_model.clear_active_override(async_db_session, settings)
        await async_db_session.commit()

        assert (settings.AI_MODEL, settings.AI_PROVIDER) == ("auto", "public")

    def test_env_default_model_reports_the_capture(self) -> None:
        settings = _Settings()
        assert active_model.env_default_model() is None
        active_model.apply_to_settings(settings, model_id="x", provider=None)
        assert active_model.env_default_model() == "auto"


class TestHeadlessResolution:
    """A worker resolving a model has no request to carry the selection.

    The webserver adopts the stored selection on every ``/ai`` request and
    the scheduler adopts it at boot. A task running in a worker does
    neither, so without this it silently runs on the ``.env`` bootstrap
    model while the dashboard shows the one that was actually chosen.
    """

    @pytest.fixture(autouse=True)
    def chosen(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def sync(target: object) -> bool:
            active_model.apply_to_settings(
                target, model_id="chosen-model", provider="ollama"
            )
            return True

        monkeypatch.setattr(active_model, "sync_from_db", sync)

    async def test_resolution_adopts_the_stored_selection(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def model_for(config: Any, _settings: object) -> tuple[str, str]:
            return "model-instance", config.model

        monkeypatch.setattr(providers, "model_for", model_for)

        assert await active_model.model_for_active(_Settings()) == (
            "model-instance",
            "chosen-model",
        )

    @pytest.mark.parametrize(
        ("pinned", "expected"), [(None, "chosen-model"), ("qwen3:4b", "qwen3:4b")]
    )
    async def test_an_agent_runs_on_the_stored_selection_unless_it_pins_one(
        self, pinned: str | None, expected: str
    ) -> None:
        """A background runner's agent (the analyst, the sentiment scorer):
        the selection in force, then the agent's own sampling and model."""
        agent = SimpleNamespace(
            temperature=0.0, max_tokens=400, model_id=pinned, provider=None
        )
        config = await active_model.config_for_active(_Settings(), agent)
        assert (config.model, config.temperature, config.max_tokens) == (
            expected,
            0.0,
            400,
        )


class TestAUsersOwnModel:
    """An app's own users may pick the model that answers them, from the list
    the operator allows (``AI_USER_MODELS``)."""

    @pytest.fixture(autouse=True)
    async def offered(
        self, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Two models on offer, one more in the catalog, every provider keyed."""

        async def usable_providers(_settings: Any) -> list[str]:
            return [p.value for p in AIProvider]

        await listed(async_db_session, "claude-a", "anthropic")
        await listed(async_db_session, "gpt-a", "openai")
        await listed(async_db_session, "gpt-unlisted", "openai")
        monkeypatch.setattr(llm_service, "get_async_session", opens(async_db_session))
        monkeypatch.setattr(llm_service, "usable_providers", usable_providers)
        monkeypatch.setattr(app_settings, "AI_USER_MODELS", ["claude-a", "gpt-a"])
        monkeypatch.setattr(app_settings, "AI_MODEL", "installs")
        monkeypatch.setattr(app_settings, "AI_PROVIDER", "public")

    @pytest.fixture
    def answers_on(
        self, mock_ai_settings: Any, monkeypatch: pytest.MonkeyPatch
    ) -> Any:
        """The model and provider a turn would run on, as asked."""

        async def run(pinned: str | None = None, **asked: Any) -> tuple[str, str]:
            async def held_agent(*_: Any, **__: Any) -> AgentConfig:
                return agent_config(model_id=pinned, provider=AIProvider.GROQ)

            service = AIService(mock_ai_settings)
            built: list[AgentConfig] = []

            async def build_turn(
                _conversation: Conversation, agent: AgentConfig, **_: Any
            ) -> None:
                built.append(agent)

            async def conversation(*_: Any, **__: Any) -> None:
                return None

            async def prepare_turn(message: str, *_: Any, **__: Any) -> Any:
                return message, None

            monkeypatch.setattr(chat_module, "held_agent", held_agent)
            monkeypatch.setattr(chat_module, "prepare_turn", prepare_turn)
            monkeypatch.setattr(service, "_build_turn", build_turn)
            monkeypatch.setattr(service, "_setup_conversation", conversation)
            await service._assemble_turn(
                "hello",
                conversation_id=None,
                user_id="7",
                agent_slug=None,
                surface=None,
                attachments=None,
                **asked,
            )
            config = service.config.for_agent(built[0])
            return config.model, config.provider.value

        return run

    async def test_a_turn_runs_on_its_users_choice_and_nobody_elses(
        self, async_db_session: AsyncSession, answers_on: Any
    ) -> None:
        assert (await set_user_model(async_db_session, 7, "claude-a")).success

        assert await answers_on(owner_user_id=7, own_model=True) == (
            "claude-a",
            "anthropic",
        )
        installs = "gpt-3.5-turbo"  # ``mock_ai_settings``
        assert (await answers_on(owner_user_id=8, own_model=True))[0] == installs
        # Off by default: the CLI, the API, a call and a job never ask.
        assert (await answers_on(owner_user_id=7))[0] == installs
        assert (await answers_on(owner_user_id=None, own_model=True))[0] == installs

    async def test_the_choice_outranks_the_agents_own_model(
        self, async_db_session: AsyncSession, answers_on: Any
    ) -> None:
        asked = {"pinned": "pin", "owner_user_id": 7, "own_model": True}
        assert await answers_on(**asked) == ("pin", "groq")

        await set_user_model(async_db_session, 7, "gpt-a")

        assert await answers_on(**asked) == ("gpt-a", "openai")

    @pytest.mark.parametrize("on_offer", [[], ["gpt-a"]])
    async def test_a_choice_that_left_the_list_is_ignored(
        self,
        async_db_session: AsyncSession,
        answers_on: Any,
        monkeypatch: pytest.MonkeyPatch,
        on_offer: list[str],
    ) -> None:
        await set_user_model(async_db_session, 7, "claude-a")
        monkeypatch.setattr(app_settings, "AI_USER_MODELS", on_offer)

        assert await get_user_model(async_db_session, 7) is None
        assert await answers_on(pinned="pin", owner_user_id=7, own_model=True) == (
            "pin",
            "groq",
        )

    @pytest.mark.parametrize(
        ("model", "said"),
        [("gpt-unlisted", "on offer"), ("gone-from-catalog", "not found in catalog")],
    )
    async def test_a_refused_choice_says_why_and_changes_nothing(
        self,
        async_db_session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
        model: str,
        said: str,
    ) -> None:
        offered = ["gpt-a", "gone-from-catalog"]
        monkeypatch.setattr(app_settings, "AI_USER_MODELS", offered)
        await set_user_model(async_db_session, 7, "gpt-a")

        refused = await set_user_model(async_db_session, 7, model)

        assert not refused.success and said in refused.message
        assert await _picks(async_db_session) == {("gpt-a", "openai", 7)}

    async def test_choosing_and_removing_leave_the_installs_model_running(
        self, async_db_session: AsyncSession
    ) -> None:
        await _pick(async_db_session, "gpt-4.1")
        await active_model.load_into_settings(async_db_session, app_settings)

        await set_user_model(async_db_session, 7, "claude-a")
        assert app_settings.AI_MODEL == "gpt-4.1"
        assert (await set_user_model(async_db_session, 7, None)).success

        assert await get_user_model(async_db_session, 7) is None
        assert await _picks(async_db_session) == {("gpt-4.1", "openai", None)}
        assert (app_settings.AI_MODEL, app_settings.AI_PROVIDER) == (
            "gpt-4.1",
            "openai",
        )
