"""The inference component: the servers it runs, and where the app asks them.

Its engine serves chat, on the host or in Docker. Speech, hearing and
embeddings have servers of their own beside it. The AI service's local
providers bring it, and RAG brings its embeddings server.
"""

import re
from typing import Any

import pytest
import typer

from aegis.cli.interactive import set_ai_service_config
from aegis.commands.remove import refuse_stranded_rag
from aegis.constants import AnswerKeys
from aegis.core.option_spec import compute_auto_requires, parse_options
from aegis.core.selection import SelectionError, check_components, stack_components
from aegis.core.service_resolver import ServiceResolver
from aegis.core.services import SERVICES, engine_change
from aegis.core.stack_rules import (
    ai_inference,
    component_option_answers,
    embedder_rule,
    local_engine_rule,
)
from tests.core._compose import compose, render, setting
from tests.core.conftest import init_answers

ENGINES = {"ollama", "llamacpp", "splash", "no_chat"}
CONTAINERS = ENGINES | {"kokoro-fastapi", "speaches", "embeddings"}
SETTINGS = "app/core/speech_settings.py.jinja"


def _with(component: str, **answers: Any) -> dict[str, Any]:
    """The answers of a project with AI and ``component``."""
    options = component_option_answers(component)
    ai = {"include_ai": True, "ai_backend": "sqlite"}
    return {**ai, "include_inference": True, **options, **answers}


def _compose(component: str, **answers: Any) -> dict[str, Any]:
    return compose(**_with(component, **answers))


@pytest.mark.parametrize(
    ("component", "engine", "placement", "containers"),
    [
        ("inference", "ollama", "host", set()),
        ("inference[docker]", "ollama", "docker", {"ollama"}),
        ("inference[ollama,docker]", "ollama", "docker", {"ollama"}),
        ("inference[llamacpp]", "llamacpp", "host", set()),
        ("inference[llamacpp,docker]", "llamacpp", "docker", {"llamacpp"}),
        # The speech server goes where the engine does: on a Mac it has a GPU
        # to use. Hearing and embeddings have none, and are always containers.
        ("inference[kokoro_fastapi]", "ollama", "host", set()),
        (
            "inference[docker,kokoro_fastapi]",
            "ollama",
            "docker",
            {"ollama", "kokoro-fastapi"},
        ),
        ("inference[speaches]", "ollama", "host", {"speaches"}),
        ("inference[docker,speaches]", "ollama", "docker", {"ollama", "speaches"}),
        ("inference[embeddings]", "ollama", "host", {"embeddings"}),
        # Splash runs on Metal, which a container does not have.
        (
            "inference[splash,docker,kokoro_fastapi]",
            "splash",
            "docker",
            {"kokoro-fastapi"},
        ),
        ("inference[no_chat,docker,embeddings]", "no_chat", "docker", {"embeddings"}),
    ],
)
def test_the_servers_a_choice_runs(
    component: str, engine: str, placement: str, containers: set[str]
) -> None:
    init = init_answers(component)
    assert init[AnswerKeys.INFERENCE] == "yes"
    assert init[AnswerKeys.INFERENCE_ENGINE] == engine
    assert init[AnswerKeys.INFERENCE_PLACEMENT] == placement
    assert init[AnswerKeys.OLLAMA_MODE] == placement  # derived, never asked
    # An add answers as init does.
    assert component_option_answers(component).items() <= init.items()

    stack = _compose(component)
    services = stack["services"]
    assert CONTAINERS & set(init["docker_services"]) == containers
    assert CONTAINERS & set(services) == containers
    assert CONTAINERS & set(services["webserver"].get("depends_on", {})) <= containers
    mounted = {
        str(v).split(":")[0] for s in services.values() for v in s.get("volumes", [])
    }
    own = stack["volumes"].keys() - compose()["volumes"].keys()
    assert own <= mounted


def test_a_stack_without_it() -> None:
    answers = init_answers()
    assert answers[AnswerKeys.INFERENCE] == "no"
    assert answers[AnswerKeys.OLLAMA_MODE] == "none"
    assert not CONTAINERS & set(answers["docker_services"])
    assert component_option_answers("redis") == {}


class TestWhereTheAppAsks:
    HOST = "http://host.docker.internal"

    @pytest.mark.parametrize(
        ("component", "key", "url"),
        [
            ("inference[kokoro_fastapi]", "SPEECH_BASE_URL", f"{HOST}:8880/v1"),
            (
                "inference[docker,kokoro_fastapi]",
                "SPEECH_BASE_URL",
                "http://kokoro-fastapi:8880/v1",
            ),
            ("inference", "SPEECH_BASE_URL", None),
            ("inference[speaches]", "HEARING_BASE_URL", "http://speaches:8000/v1"),
            ("inference", "HEARING_BASE_URL", None),
            ("inference[embeddings]", "EMBEDDINGS_BASE_URL", "http://embeddings:8080"),
            ("inference", "EMBEDDINGS_BASE_URL", None),
            ("inference[llamacpp]", "LLAMACPP_BASE_URL", f"{HOST}:8080"),
            ("inference[llamacpp,docker]", "LLAMACPP_BASE_URL", "http://llamacpp:8080"),
            ("inference[splash,docker]", "SPLASH_BASE_URL", f"{HOST}:8095"),
            ("inference[splash,docker]", "INFERENCE_ENGINE", "splash"),
        ],
    )
    def test_for_each_server(self, component: str, key: str, url: str | None) -> None:
        assert setting(SETTINGS, key, **_with(component)) == url

    def test_without_ai_the_settings_are_there_too(self) -> None:
        answers = _with("inference", include_ai=False, ai_voice=False)
        assert "    SpeechServerSettings,\n" in render(
            "app/core/config.py.jinja", **answers
        )

    def test_a_host_shell_asks_the_port_compose_publishes(self) -> None:
        """Before ``make serve`` has picked the ports. A server published on a
        port that is not its container's own is named in ``PUBLISHED``: on the
        host that port is another server's. The picking starts there too."""
        answers = _with("inference[speaches,embeddings]")
        dev = compose("dev", **answers)
        moved = {
            service: (found[1], int(found[2]))
            for service, spec in dev["services"].items()
            for port in spec.get("ports", [])
            if (found := re.search(r"\$\{(\w+)_HOST_PORT:-(\d+)\}:(\d+)", str(port)))
            and found[2] != found[3]
        }
        assert {"speaches", "embeddings"} <= set(moved)
        published = setting("app/core/speech_server.py", "PUBLISHED")
        assert published == {service: port for service, (_, port) in moved.items()}
        resolver = render("scripts/resolve_ports.py")
        for name, port in moved.values():
            assert re.search(rf'"{name}_PORT_BASE",\s*"{port}"', resolver), name


class TestTheContainers:
    def test_each_keeps_its_models_between_restarts(self) -> None:
        kept = {
            "speaches": "speaches-models",
            "embeddings": "embeddings-models",
            "llamacpp": "llamacpp-data",
        }
        found = _compose("inference[llamacpp,docker,speaches,embeddings]")
        for service, volume in kept.items():
            mounts = found["services"][service]["volumes"]
            assert volume in {mount.split(":")[0] for mount in mounts}, service

    def test_the_hearing_model_stays_loaded(self) -> None:
        speaches = _compose("inference[speaches]")["services"]["speaches"]
        assert speaches["environment"]["STT_MODEL_TTL"] == "-1"

    def test_the_speech_server_reports_all_it_can(self) -> None:
        """Overseer shows its model and its process only where these are on."""
        services = _compose("inference[docker,kokoro_fastapi]")["services"]
        environment = services["kokoro-fastapi"]["environment"]
        assert environment["ALLOW_DEV_UNLOAD"] == "true"
        assert environment["ENABLE_DEBUG_ENDPOINTS"] == "true"

    def test_the_embeddings_server_serves_the_model_the_settings_name(self) -> None:
        """Settings refuses a key it does not declare, so ``.env`` can name
        another only if it is one, defaulted as compose defaults it."""
        answers = _with("inference[embeddings]")
        command = _compose("inference[embeddings]")["services"]["embeddings"]["command"]
        assert "--embeddings" in command
        default = re.search(r"\$\{EMBEDDINGS_MODEL:-([^}]+)\}", " ".join(command))
        assert default
        assert setting(SETTINGS, "EMBEDDINGS_MODEL", **answers) == default[1]

    def test_llama_server_is_a_router_that_starts_on_the_chat_model(self) -> None:
        """Several models, each loaded when asked for and freed after.
        ``LLAMACPP_MODEL`` is a preset it loads at start, listed under the
        name that chat starts on."""
        found = _compose("inference[llamacpp,docker]")
        service = found["services"]["llamacpp"]
        assert service["image"].startswith("ghcr.io/ggml-org/llama.cpp:server")
        assert found["services"]["webserver"]["depends_on"]["llamacpp"]
        command = service["command"]
        assert {"--jinja", "--metrics", "-np"} <= set(command)
        assert not {"-hf", "-m", "--alias"} & set(command)
        said = dict(zip(command, command[1:], strict=False))
        assert said["--models-max"] == "1"
        # It refuses a folder that is not there. A mount always is.
        mounts = dict(volume.split(":")[::-1] for volume in service["volumes"])
        assert mounts[said["--models-dir"]] in found["volumes"]

        [preset] = [
            found["configs"][each["source"]]["content"]
            for each in service["configs"]
            if each["target"] == said["--models-preset"]
        ]
        assert "load-on-startup = true" in preset
        default = re.search(r"^\[\$\{LLAMACPP_MODEL:-(.+)\}\]$", preset, re.M)
        assert default
        answers = _with("inference[llamacpp,docker]", ai_providers="llamacpp")
        assert setting(SETTINGS, "LLAMACPP_MODEL", **answers) == default[1]
        assert f"\nAI_MODEL={default[1]}\n" in render(".env.example.jinja", **answers)

    def test_splash_has_a_target_to_start_it_on_the_host(self) -> None:
        answers = _with("inference", inference_placement="docker")
        makefile = render("Makefile.jinja", **answers)
        assert "\nsplash: " in makefile and "\nllama: " not in makefile


class TestWhatBringsIt:
    @pytest.mark.parametrize(
        ("service", "brought"),
        [
            ("ai[ollama,sqlite]", "inference"),
            ("ai[llamacpp,sqlite]", "inference[llamacpp]"),
            ("ai[splash,sqlite]", "inference[splash]"),
            ("ai[openai]", None),
        ],
    )
    def test_a_local_provider_brings_its_engine(
        self, service: str, brought: str | None
    ) -> None:
        ai = SERVICES["ai"]
        requires = compute_auto_requires(ai, parse_options(service, ai))
        found = [each for each in requires if each.startswith("inference")]
        assert found == ([brought] if brought else [])

    @pytest.mark.parametrize(
        ("providers", "rag", "brought"),
        [
            # A hosted provider with no embedding model to ask, OpenAI aside.
            (["anthropic"], True, ["inference[no_chat,embeddings]"]),
            (["public"], True, ["inference[no_chat,embeddings]"]),
            # These chat and do not embed.
            (["llamacpp"], True, ["inference[llamacpp,embeddings]"]),
            (["splash"], True, ["inference[splash,embeddings]"]),
            (["ollama"], True, ["inference"]),
            (["openai", "anthropic"], True, []),
            (["anthropic"], False, []),
            (["llamacpp"], False, ["inference[llamacpp]"]),
            (["splash"], False, ["inference[splash]"]),
        ],
    )
    def test_rag_brings_what_embeds(
        self, providers: list[str], rag: bool, brought: list[str]
    ) -> None:
        assert ai_inference(providers, rag) == brought

    @pytest.mark.parametrize(
        ("service", "brought"),
        [
            ("ai[anthropic,rag]", ["inference[no_chat,embeddings]"]),
            ("ai[rag]", ["inference[no_chat,embeddings]"]),
            ("ai[anthropic,rag,embed_in_process]", []),
            ("ai[openai,rag]", []),
            ("ai[anthropic]", []),
        ],
    )
    def test_choosing_the_service_brings_it(
        self, service: str, brought: list[str]
    ) -> None:
        _, components = ServiceResolver.resolve_service_dependencies([service])
        assert [c for c in components if c.startswith("inference")] == brought

    @pytest.mark.parametrize(
        ("components", "options", "embeds_there", "engine"),
        [
            ((), "rag,anthropic", "yes", "no_chat"),
            ((), "rag,anthropic,embed_in_process", "no", None),
            (("inference[llamacpp,embeddings]",), "rag,anthropic", "yes", "llamacpp"),
            (("inference[llamacpp]",), "rag,anthropic", "no", "llamacpp"),
        ],
    )
    def test_where_a_new_projects_rag_embeds(
        self,
        components: tuple[str, ...],
        options: str,
        embeds_there: str,
        engine: str | None,
    ) -> None:
        """In its container the app holds no embedding model, nor torch."""
        found = init_answers(*components, services=(f"ai[sqlite,{options}]",))
        assert found[AnswerKeys.AI_RAG_EMBED_SERVER] == embeds_there
        assert found[AnswerKeys.INFERENCE] == ("yes" if engine else "no")
        assert engine is None or found[AnswerKeys.INFERENCE_ENGINE] == engine
        assert ("embeddings" in found["docker_services"]) is (embeds_there == "yes")

    @pytest.mark.parametrize(
        ("asked", "engine"),
        [("inference", "llamacpp"), ("inference[ollama]", "ollama")],
    )
    def test_an_engine_not_named_is_the_providers(
        self, asked: str, engine: str
    ) -> None:
        """``aegis add inference`` beside ``ai[llamacpp]``."""
        answers = component_option_answers(asked, ["llamacpp"])
        assert answers[AnswerKeys.INFERENCE_ENGINE] == engine

    def test_and_at_init(self) -> None:
        """The interactive flow asks only where it runs."""
        set_ai_service_config("ai", providers=["llamacpp"])
        ai = ("ai[pydantic-ai,sqlite,llamacpp]",)
        found = init_answers("inference[docker]", services=ai)
        assert found[AnswerKeys.INFERENCE_ENGINE] == "llamacpp"
        assert "llamacpp" in found["docker_services"]


class TestWhatIsRefused:
    @pytest.mark.parametrize(
        ("components", "service", "why"),
        [
            # A local provider chats with the engine of its name.
            ("inference[ollama]", "ai[llamacpp]", "engine"),
            ("inference[llamacpp]", "ai[ollama]", "engine"),
            ("inference[no_chat]", "ai[ollama]", "engine"),
            ("inference[llamacpp,docker]", "ai[llamacpp]", None),
            # RAG told to embed in a server the stack does not run.
            ("inference[no_chat]", "ai[anthropic,rag,embed_server]", "embed"),
            ("inference[llamacpp]", "ai[llamacpp,rag,embed_server]", "embed"),
            ("inference[docker]", "ai[llamacpp,rag,embed_server]", "embed"),
            ("inference[no_chat,embeddings]", "ai[anthropic,rag,embed_server]", None),
            ("inference[llamacpp]", "ai[llamacpp,rag]", None),
            # What the service brings counts.
            ("database", "ai[ollama,sqlite,rag,embed_server]", None),
            ("database", "ai[sqlite,rag,embed_server]", None),
        ],
    )
    def test_a_stack_whose_ai_has_nothing_to_run_on(
        self, components: str, service: str, why: str | None
    ) -> None:
        if why is None:
            assert components in stack_components([components], [service])
            return
        with pytest.raises(SelectionError, match=why):
            stack_components([components], [service])

    @pytest.mark.parametrize("server", ["embeddings", "kokoro_fastapi", "speaches"])
    def test_no_chat_needs_another_server(self, server: str) -> None:
        beside = f"inference[no_chat,{server}]"
        assert beside in check_components(beside)
        for alone in ("inference[no_chat]", "inference[no_chat,docker]"):
            with pytest.raises(SelectionError, match="no_chat"):
                check_components(alone)

    @pytest.mark.parametrize(
        ("providers", "engine", "refused"),
        [
            (["llamacpp"], "ollama", True),
            (["ollama", "openai"], "ollama", False),
            (["openai"], "no_chat", False),
        ],
    )
    def test_a_provider_added_to_another_engine(
        self, providers: list[str], engine: str, refused: bool
    ) -> None:
        assert bool(local_engine_rule(providers, engine)) is refused

    AI = {"include_ai": True, "ai_providers": "ollama,openai"}
    RAG = {
        "include_ai": True,
        "ai_rag": True,
        "ai_rag_embed_server": True,
        "ai_providers": "anthropic",
    }
    ON_OLLAMA = {**RAG, "include_inference": True, "inference_engine": "ollama"}
    SERVED = {"include_inference": True, "inference_embeddings": "embeddings"}

    @pytest.mark.parametrize(
        ("answers", "asked", "installed", "change"),
        [
            # A switch moves the local provider; a first add does not.
            (AI, {"inference_engine": "llamacpp"}, True, "llamacpp,openai"),
            (AI, {"inference_engine": "ollama"}, False, None),
            ({}, {"inference_engine": "no_chat"}, False, None),
            # With no chat server there is nothing to move it to.
            (AI, {"inference_engine": "no_chat"}, True, "!ollama"),
            (AI, {"inference_engine": "no_chat"}, False, "!ollama"),
            # And RAG that embeds through Ollama is left with nothing.
            (ON_OLLAMA, {"inference_engine": "no_chat"}, True, "!embeddings"),
            (
                ON_OLLAMA,
                {"inference_engine": "no_chat", "inference_embeddings": "embeddings"},
                True,
                "anthropic",
            ),
            (
                {**ON_OLLAMA, "ai_providers": "openai"},
                {"inference_engine": "no_chat"},
                True,
                "openai",
            ),
        ],
    )
    def test_an_engine_change_that_strands_the_ai_service(
        self,
        answers: dict[str, Any],
        asked: dict[str, str],
        installed: bool,
        change: str | None,
    ) -> None:
        """To its providers, or ``!`` and what the refusal names."""
        if change and change.startswith("!"):
            with pytest.raises(ValueError, match=change[1:]):
                engine_change(answers, asked, installed=installed)
            return
        moved = {"ai_providers": change} if change else {}
        assert engine_change(answers, asked, installed=installed) == moved

    @pytest.mark.parametrize(
        ("changes", "stranded"),
        [
            ({}, True),
            ({"include_inference": True}, False),  # Ollama, its default
            (SERVED, False),
            ({"ai_providers": "anthropic,openai"}, False),
            ({"ai_rag_embed_server": False}, False),
            ({"include_ai": False}, False),
        ],
    )
    def test_rag_with_nothing_to_embed_with(
        self, changes: dict[str, Any], stranded: bool
    ) -> None:
        assert (embedder_rule({**self.RAG, **changes}) is not None) is stranded

    @pytest.mark.parametrize(
        ("removing", "provider", "force", "refused"),
        [
            ("inference", "anthropic", False, True),
            ("inference", "anthropic", True, False),
            ("inference", "openai", False, False),
            ("redis", "anthropic", False, False),
        ],
    )
    def test_removing_what_rag_embeds_with(
        self, removing: str, provider: str, force: bool, refused: bool
    ) -> None:
        answers = {**self.RAG, **self.SERVED, "ai_providers": provider}
        if refused:
            with pytest.raises(typer.Exit):
                refuse_stranded_rag([removing], answers, force=force)
        else:
            refuse_stranded_rag([removing], answers, force=force)


class TestTheAiServiceBesideIt:
    CONFIG = "app/core/config.py.jinja"

    @pytest.mark.parametrize(
        ("component", "in_server", "provider", "model"),
        [
            # Asked as OpenAI's API is, for the model the server lists.
            ("inference[embeddings]", True, "openai", "nomic-embed-text"),
            # The server added later: RAG keeps the model it embedded with.
            ("inference[embeddings]", False, "sentence-transformers", None),
            (None, False, "sentence-transformers", None),
        ],
    )
    def test_the_model_rag_embeds_with(
        self, component: str | None, in_server: bool, provider: str, model: str | None
    ) -> None:
        on = {"include_ai": True, "ai_rag": True, "ai_rag_embed_server": in_server}
        answers = {**(_with(component) if component else {}), **on}
        assert setting(self.CONFIG, "RAG_EMBEDDING_PROVIDER", **answers) == provider
        assert setting(self.CONFIG, "RAG_EMBEDDING_MODEL", **answers) == model
        if model:
            assert f"${{RAG_EMBEDDING_MODEL:-{model}}}" in render(
                "docker-compose.yml.jinja", **answers
            )

    @pytest.mark.parametrize("present", [True, False])
    def test_local_models_are_in_the_catalog(self, present: bool) -> None:
        """Whichever provider is the active one: a model pulled here belongs
        in the picker beside the hosted ones."""
        startup = "app/components/backend/startup/llm_catalog.py.jinja"
        job = "app/services/ai/jobs.py.jinja"
        ai = {"include_ai": True, "ai_backend": "sqlite", "include_inference": present}
        assert ('source="local"' in render(startup, **ai)) is present
        assert ('source="all"' in render(job, **ai)) is present
        assert "AI_PROVIDER" not in render(startup, **ai)

    def test_the_ollama_settings_are_where_they_always_were(self) -> None:
        """Moved, they conflict in every existing project's merge."""
        answers = {"include_ai": True, "ai_backend": "sqlite", "ollama_mode": "none"}
        config = render(self.CONFIG, include_inference=False, **answers)
        before, _, block = config.partition("    OLLAMA_BASE_URL: ")
        key, *heading = before.splitlines()[-4:]
        assert key.startswith("    COHERE_API_KEY: ")
        assert heading == ["", "    # Ollama settings (local LLM inference)", ""]
        _, _, after = block.partition("    OLLAMA_API_KEY: ")
        assert after.split("\n")[1:3] == ["", "    # Conversation settings"]
