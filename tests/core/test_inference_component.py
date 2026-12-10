"""The inference component: local model serving as infrastructure.

Ollama used to be one AI provider with a hidden ``ollama_mode`` question
deciding where it ran. It is now a component with two axes, the engine
(``ollama``) and where it runs (``host`` or ``docker``), declared as options
so ``inference[ollama,docker]`` parses like any bracketed plugin. The AI
service's ``ollama`` provider pulls it in; ``ollama_mode`` survives only as a
value aegis derives from the component, never asked.
"""

import ast
import re
from typing import Any

import pytest

from aegis.constants import AnswerKeys, ComponentNames
from aegis.core.components import COMPONENTS, ComponentType
from aegis.core.option_spec import compute_auto_requires, parse_options
from aegis.core.services import SERVICES
from aegis.core.template_generator import TemplateGenerator
from tests.core._compose import load


def test_inference_is_an_infrastructure_component() -> None:
    spec = COMPONENTS[ComponentNames.INFERENCE]
    assert spec.type is ComponentType.INFRASTRUCTURE
    assert spec.docker_services == [
        "ollama",
        "llamacpp",
        "kokoro-fastapi",
        "speaches",
        "embeddings",
    ]
    assert spec.marker_path == "app/components/inference/ollama.py"
    assert "app/components/inference" in spec.files.primary


def test_the_engine_placement_and_speech_server_parse_from_brackets() -> None:
    spec = COMPONENTS[ComponentNames.INFERENCE]
    assert parse_options("inference", spec) == {
        "engine": "ollama",
        "placement": "host",
        "speech": "none",
        "hearing": "none",
        "embeddings": "none",
    }
    assert parse_options("inference[docker]", spec)["placement"] == "docker"
    assert parse_options(
        "inference[ollama,docker,kokoro_fastapi,speaches,embeddings]", spec
    ) == {
        "engine": "ollama",
        "placement": "docker",
        "speech": "kokoro_fastapi",
        "hearing": "speaches",
        "embeddings": "embeddings",
    }


def test_a_speech_server_in_docker_is_a_container_of_its_own() -> None:
    """It follows the component's placement: a compose service on docker,
    the machine's own on the host."""

    def context(component: str) -> dict[str, Any]:
        return TemplateGenerator("demo", [component]).get_template_context()

    found = context("inference[docker,kokoro_fastapi]")
    assert found[AnswerKeys.INFERENCE_SPEECH] == "kokoro_fastapi"
    assert "kokoro-fastapi" in found["docker_services"]
    for elsewhere in ("inference[kokoro_fastapi]", "inference[docker]"):
        assert "kokoro-fastapi" not in context(elsewhere)["docker_services"]


def test_a_hearing_server_is_a_container_wherever_the_engine_runs() -> None:
    """speaches runs in Docker either way (it has no host GPU to use, as
    Kokoro-FastAPI has on a Mac), so the placement does not move it."""

    def context(component: str) -> dict[str, Any]:
        return TemplateGenerator("demo", [component]).get_template_context()

    for component in ("inference[speaches]", "inference[docker,speaches]"):
        found = context(component)
        assert found[AnswerKeys.INFERENCE_HEARING] == "speaches"
        assert "speaches" in found["docker_services"]
    assert "speaches" not in context("inference[docker]")["docker_services"]


def test_an_embeddings_server_is_a_container_and_takes_torch_out_of_rag() -> None:
    """It runs in Docker wherever the engine does, and RAG then embeds
    through it: the app holds no embedding model, with or without Ollama."""

    def context(*parts: str, services: list[str] | None = None) -> dict[str, Any]:
        return TemplateGenerator(
            "demo", list(parts), selected_services=services
        ).get_template_context()

    for component in ("inference[embeddings]", "inference[docker,embeddings]"):
        found = context(component)
        assert found[AnswerKeys.INFERENCE_EMBEDDINGS] == "embeddings"
        assert "embeddings" in found["docker_services"]
    assert "embeddings" not in context("inference[docker]")["docker_services"]

    rag = ["ai[sqlite,rag,anthropic]"]  # a provider that embeds nothing
    with_it = context("inference[llamacpp,embeddings]", services=rag)
    assert with_it[AnswerKeys.AI_RAG_EMBED_SERVER] == "yes"
    assert (
        context("inference[llamacpp]", services=rag)[AnswerKeys.AI_RAG_EMBED_SERVER]
        == "no"
    )


def test_a_new_rag_brings_the_embeddings_server_where_nothing_embeds() -> None:
    """A hosted provider with no embedding model to ask (anything but
    OpenAI) has RAG bring the component with its embeddings server and no
    chat server; llama.cpp, which chats and does not embed, takes the
    server beside it. OpenAI and Ollama bring nothing more than before."""
    from aegis.core.service_resolver import ServiceResolver
    from aegis.core.stack_rules import ai_inference

    alone = ["inference[no_chat,embeddings]"]
    assert ai_inference(["anthropic"], True) == alone
    assert ai_inference(["public"], True) == alone
    assert ai_inference(["llamacpp"], True) == ["inference[llamacpp,embeddings]"]
    assert ai_inference(["ollama"], True) == ["inference"]
    assert ai_inference(["openai", "anthropic"], True) == []
    assert ai_inference(["anthropic"], False) == []
    assert ai_inference(["llamacpp"], False) == ["inference[llamacpp]"]
    assert ai_inference(["splash"], False) == ["inference[splash]"]
    assert ai_inference(["splash"], True) == ["inference[splash,embeddings]"]

    def brought(service: str) -> list[str]:
        return ServiceResolver.resolve_service_dependencies([service])[1]

    assert alone[0] in brought("ai[anthropic,rag]")
    assert alone[0] in brought("ai[rag]")
    for kept in (
        "ai[anthropic,rag,embed_in_process]",
        "ai[openai,rag]",
        "ai[anthropic]",
    ):
        assert not [c for c in brought(kept) if c.startswith("inference")]


def test_a_stack_generated_with_rag_on_a_hosted_provider_embeds_in_a_container() -> (
    None
):
    def context(*parts: str, service: str) -> dict[str, Any]:
        return TemplateGenerator(
            "demo", list(parts), selected_services=[service]
        ).get_template_context()

    found = context(service="ai[sqlite,rag,anthropic]")
    assert found[AnswerKeys.AI_RAG_EMBED_SERVER] == "yes"
    assert found[AnswerKeys.include_key("inference")] == "yes"
    assert found[AnswerKeys.INFERENCE_ENGINE] == "no_chat"
    assert "embeddings" in found["docker_services"]

    kept = context(service="ai[sqlite,rag,anthropic,embed_in_process]")
    assert kept[AnswerKeys.AI_RAG_EMBED_SERVER] == "no"
    assert kept[AnswerKeys.include_key("inference")] == "no"


def test_the_embeddings_server_says_where_the_app_reaches_it() -> None:
    def address(**answers: object) -> str:
        found = _render("app/core/speech_settings.py.jinja", **answers)
        return next(
            line for line in found.splitlines() if "EMBEDDINGS_BASE_URL:" in line
        )

    on = address(include_inference=True, inference_embeddings="embeddings")
    assert on.endswith('"http://embeddings:8080"')
    assert address(include_inference=True, inference_embeddings="none").endswith(
        "= None"
    )
    assert address(include_inference=False).endswith("= None")


def test_the_embeddings_container_serves_one_model_kept_in_a_volume() -> None:
    def compose(**answers: object) -> str:
        return _render("docker-compose.yml.jinja", include_inference=True, **answers)

    off = compose(ollama_mode="host", inference_embeddings="none")
    assert "embeddings:" not in off
    found = load(compose(ollama_mode="host", inference_embeddings="embeddings"))
    server = found["services"]["embeddings"]
    assert "--embeddings" in server["command"]
    assert "embeddings-models" in found["volumes"]
    # Its model is a setting, so ``.env`` may name another: Settings refuses
    # a key it does not know. Defaulted as compose defaults it.
    default = re.search(r"\$\{EMBEDDINGS_MODEL:-([^}]+)\}", " ".join(server["command"]))
    assert default
    settings = _render(
        "app/core/speech_settings.py.jinja",
        include_inference=True,
        ollama_mode="host",
        inference_embeddings="embeddings",
    )
    assert f'EMBEDDINGS_MODEL: str = "{default[1]}"' in settings


def test_a_host_shell_defaults_to_the_port_compose_publishes() -> None:
    """Before ``make serve`` has resolved the ports, a shell on the host
    asks each server where compose publishes it by default
    (``speech_server.PUBLISHED``): every one published on a port other
    than its container's, which on the host is another server's. The port
    resolver starts from the same number."""
    dev = load(
        _render(
            "docker-compose.dev.yml.jinja",
            include_inference=True,
            ollama_mode="host",
            inference_hearing="speaches",
            inference_embeddings="embeddings",
        )
    )
    moved: dict[str, tuple[str, str]] = {}
    for service, spec in dev["services"].items():
        for port in spec.get("ports", []):
            found = re.search(r"\$\{(\w+)_HOST_PORT:-(\d+)\}:(\d+)", str(port))
            if found and found[2] != found[3]:
                moved[service] = (found[1], found[2])
    assert {"speaches", "embeddings"} <= set(moved)
    reach = _render("app/core/speech_server.py")
    resolver = _render("scripts/resolve_ports.py")
    published = re.search(r"^PUBLISHED = (\{.*\})$", reach, re.M)
    assert published
    assert ast.literal_eval(published[1]) == {
        service: int(port) for service, (_, port) in moved.items()
    }
    for name, port in moved.values():
        assert re.search(rf'"{name}_PORT_BASE",\s*"{port}"', resolver), name


def test_rag_embeds_through_the_embeddings_server_by_default() -> None:
    """Asked as OpenAI's API is, at the server, for the model it serves."""

    def settings(**answers: object) -> str:
        return _render(
            "app/core/config.py.jinja", include_ai=True, ai_rag=True, **answers
        )

    on = settings(
        include_inference=True,
        inference_embeddings="embeddings",
        ai_rag_embed_server=True,
        ollama_mode="host",
        inference_engine="ollama",
    )
    assert 'RAG_EMBEDDING_PROVIDER: str = "openai"' in on
    assert 'RAG_EMBEDDING_MODEL: str | None = "nomic-embed-text"' in on
    # Listed under that name by the server, or RAG finds no such model.
    compose = _render(
        "docker-compose.yml.jinja",
        include_inference=True,
        ollama_mode="host",
        inference_embeddings="embeddings",
    )
    assert "${RAG_EMBEDDING_MODEL:-nomic-embed-text}" in compose
    # RAG still embedding in the app (the server added later) keeps its model.
    in_app = settings(
        include_inference=True,
        inference_embeddings="embeddings",
        ai_rag_embed_server=False,
        ollama_mode="host",
    )
    assert "RAG_EMBEDDING_MODEL: str | None = None" in in_app
    assert 'RAG_EMBEDDING_PROVIDER: str = "sentence-transformers"' in in_app
    off = settings(include_inference=False, ai_rag_embed_server=False)
    assert "RAG_EMBEDDING_MODEL: str | None = None" in off


def test_the_hearing_server_says_where_the_app_reaches_it() -> None:
    def address(**answers: object) -> str:
        found = _render("app/core/speech_settings.py.jinja", **answers)
        return next(line for line in found.splitlines() if "HEARING_BASE_URL:" in line)

    on = address(include_inference=True, inference_hearing="speaches")
    assert on.endswith('"http://speaches:8000/v1"')
    assert address(include_inference=True, inference_hearing="none").endswith("= None")


def test_the_hearing_container_keeps_parakeet_loaded() -> None:
    """Never unloaded once a call loads it, and its files kept in a volume,
    so only the first call ever downloads them."""

    def compose(**answers: object) -> str:
        return _render("docker-compose.yml.jinja", include_inference=True, **answers)

    assert "speaches:" not in compose(ollama_mode="host", inference_hearing="none")
    found = load(compose(ollama_mode="host", inference_hearing="speaches"))
    speaches = found["services"]["speaches"]
    assert speaches["environment"]["STT_MODEL_TTL"] == "-1"
    assert "speaches-models" in found["volumes"]


def test_the_speech_server_says_where_the_app_reaches_it() -> None:
    def address(**answers: object) -> str:
        found = _render("app/core/speech_settings.py.jinja", **answers)
        return next(line for line in found.splitlines() if "SPEECH_BASE_URL:" in line)

    # Settings carry it with the component, with or without ai[voice].
    config = _render(
        "app/core/config.py.jinja",
        include_ai=False,
        ai_voice=False,
        include_inference=True,
        ollama_mode="host",
    )
    assert "    SpeechServerSettings,\n" in config

    assert address(ollama_mode="host", inference_speech="kokoro_fastapi").endswith(
        '"http://host.docker.internal:8880/v1"'
    )
    assert address(ollama_mode="docker", inference_speech="kokoro_fastapi").endswith(
        '"http://kokoro-fastapi:8880/v1"'
    )
    assert address(ollama_mode="host", inference_speech="none").endswith("= None")


def test_only_a_speech_server_in_docker_ships_a_container() -> None:
    def compose(**answers: object) -> str:
        return _render("docker-compose.yml.jinja", include_inference=True, **answers)

    assert "kokoro-fastapi:" in compose(
        ollama_mode="docker", inference_speech="kokoro_fastapi"
    )
    assert "kokoro-fastapi:" not in compose(
        ollama_mode="host", inference_speech="kokoro_fastapi"
    )
    assert "kokoro-fastapi:" not in compose(
        ollama_mode="docker", inference_speech="none"
    )


def test_the_speech_container_reports_all_it_can() -> None:
    """Overseer > Inference > Kokoro-FastAPI shows its model and its process only
    where Kokoro-FastAPI was started with the flags that open them."""
    found = _compose(inference_speech="kokoro_fastapi")
    environment = found["services"]["kokoro-fastapi"]["environment"]
    assert environment["ALLOW_DEV_UNLOAD"] == environment["ENABLE_DEBUG_ENDPOINTS"]
    assert environment["ALLOW_DEV_UNLOAD"] == "true"


def test_the_ollama_provider_pulls_inference_in() -> None:
    ai = SERVICES["ai"]
    with_ollama = parse_options("ai[ollama,sqlite]", ai)
    assert ComponentNames.INFERENCE in compute_auto_requires(ai, with_ollama)
    without = parse_options("ai[openai]", ai)
    assert ComponentNames.INFERENCE not in compute_auto_requires(ai, without)


def test_ollama_mode_follows_the_component() -> None:
    """``ollama_mode`` is derived, never asked: the placement, or none."""
    docker = TemplateGenerator("demo", ["inference[docker]"]).get_template_context()
    assert docker[AnswerKeys.OLLAMA_MODE] == "docker"
    off = TemplateGenerator("demo", []).get_template_context()
    assert off[AnswerKeys.OLLAMA_MODE] == "none"


def test_both_axes_in_one_bracket_reach_init() -> None:
    context = TemplateGenerator(
        "demo", ["inference[ollama,docker]"]
    ).get_template_context()
    assert context[AnswerKeys.INFERENCE_PLACEMENT] == "docker"
    assert context[AnswerKeys.OLLAMA_MODE] == "docker"


def test_adding_the_component_answers_every_axis_and_ollama_mode() -> None:
    """One helper for every add path: ``aegis add inference[...]`` and the
    component ``aegis add-service ai[ollama]`` pulls in."""
    from aegis.core.stack_rules import component_option_answers

    assert component_option_answers("inference") == {
        AnswerKeys.INFERENCE_ENGINE: "ollama",
        AnswerKeys.INFERENCE_PLACEMENT: "host",
        AnswerKeys.INFERENCE_SPEECH: "none",
        AnswerKeys.INFERENCE_HEARING: "none",
        AnswerKeys.INFERENCE_EMBEDDINGS: "none",
        AnswerKeys.OLLAMA_MODE: "host",
    }
    assert (
        component_option_answers("inference[ollama,docker]")[AnswerKeys.OLLAMA_MODE]
        == "docker"
    )
    assert component_option_answers("redis") == {}


def test_removing_the_component_resets_ollama_mode() -> None:
    reset = COMPONENTS[ComponentNames.INFERENCE].reset_answers_on_remove
    assert reset[AnswerKeys.OLLAMA_MODE] == "none"
    assert reset[AnswerKeys.INFERENCE_SPEECH] == "none"
    assert reset[AnswerKeys.INFERENCE_HEARING] == "none"
    assert reset[AnswerKeys.INFERENCE_EMBEDDINGS] == "none"


def test_the_template_context_carries_the_component() -> None:
    context = TemplateGenerator("demo", ["inference[docker]"]).get_template_context()
    assert context[AnswerKeys.INFERENCE] == "yes"
    assert context[AnswerKeys.INFERENCE_ENGINE] == "ollama"
    assert context[AnswerKeys.INFERENCE_PLACEMENT] == "docker"
    assert "ollama" in context["docker_services"]


def test_on_the_host_there_is_no_ollama_container() -> None:
    context = TemplateGenerator("demo", ["inference"]).get_template_context()
    assert context[AnswerKeys.INFERENCE_PLACEMENT] == "host"
    assert "ollama" not in context["docker_services"]


def test_without_the_component_it_is_off() -> None:
    context = TemplateGenerator("demo", []).get_template_context()
    assert context[AnswerKeys.INFERENCE] == "no"


def _render(path: str, **overrides: object) -> str:
    from jinja2 import Environment, FileSystemLoader

    from aegis.core.component_files import get_copier_defaults, get_template_path

    env = Environment(loader=FileSystemLoader(str(get_template_path())))
    context = {
        **get_copier_defaults(),
        "project_slug": "demo",
        "include_ai": True,
        "ai_backend": "sqlite",
        **overrides,
    }
    return env.get_template("{{ project_slug }}/" + path).render(context)


def test_the_catalog_takes_local_models_whenever_inference_is_present() -> None:
    """Not only when a local provider is the active one: a model pulled locally
    belongs in the picker next to the hosted ones."""
    startup = "app/components/backend/startup/llm_catalog.py.jinja"
    on = _render(startup, include_inference=True)
    assert 'source="local"' in on
    assert "AI_PROVIDER" not in on
    assert 'source="local"' not in _render(startup, include_inference=False)

    job = "app/services/ai/jobs.py.jinja"
    assert 'source="all"' in _render(job, include_inference=True)
    assert 'source="all"' not in _render(job, include_inference=False)


def test_ai_projects_keep_the_ollama_settings_where_they_were() -> None:
    """The block moved behind its own gate (inference needs it without AI),
    but an AI project renders it in the same place, blank lines and all: a
    shift would conflict in every existing project's three-way merge."""
    config = _render(
        "app/core/config.py.jinja",
        include_ai=True,
        ollama_mode="none",
        include_inference=False,
    )
    assert (
        "    COHERE_API_KEY: str | None = None\n\n    # Ollama settings (local LLM inference)\n\n"
        '    OLLAMA_BASE_URL: str = "http://localhost:11434"'
    ) in config
    assert (
        "    OLLAMA_API_KEY: str | None = None  # Optional, usually not needed\n\n"
        "    # Conversation settings\n"
    ) in config


def test_the_llamacpp_provider_pulls_in_its_engine() -> None:
    ai = SERVICES["ai"]
    brought = compute_auto_requires(ai, parse_options("ai[llamacpp,sqlite]", ai))
    assert "inference[llamacpp]" in brought
    assert "inference" not in brought


def test_the_splash_provider_pulls_in_its_engine() -> None:
    ai = SERVICES["ai"]
    brought = compute_auto_requires(ai, parse_options("ai[splash,sqlite]", ai))
    assert "inference[splash]" in brought
    assert "inference" not in brought


def test_splash_stays_on_the_host_whatever_the_placement() -> None:
    """It runs on Metal, which a container does not have: placed in Docker,
    the component's other servers get their containers and Splash none,
    and the app still asks the host for it."""
    found = TemplateGenerator(
        "demo", ["inference[splash,docker,kokoro_fastapi]"]
    ).get_template_context()
    assert found[AnswerKeys.INFERENCE_ENGINE] == "splash"
    assert found["docker_services"][-1] == "kokoro-fastapi"
    assert "splash" not in found["docker_services"]

    compose = _compose(inference_engine="splash", inference_placement="docker")
    assert not {"splash", "ollama", "llamacpp"} & set(compose["services"])
    assert not any(v.startswith("splash") for v in compose.get("volumes") or {})
    assert "splash" not in compose["services"]["webserver"].get("depends_on", {})
    settings = _render(
        "app/core/speech_settings.py.jinja",
        include_inference=True,
        inference_engine="splash",
        inference_placement="docker",
        ollama_mode="docker",
    )
    assert 'INFERENCE_ENGINE: str = "splash"' in settings
    assert 'SPLASH_BASE_URL: str = "http://host.docker.internal:8095"' in settings
    makefile = _render(
        "Makefile.jinja", include_inference=True, inference_placement="docker"
    )
    assert "\nsplash: " in makefile and "\nllama: " not in makefile


def test_llamacpp_in_docker_runs_its_own_container() -> None:
    def context(component: str) -> dict[str, Any]:
        return TemplateGenerator("demo", [component]).get_template_context()

    found = context("inference[llamacpp,docker,kokoro_fastapi]")
    assert found[AnswerKeys.INFERENCE_ENGINE] == "llamacpp"
    assert found["docker_services"][-2:] == ["llamacpp", "kokoro-fastapi"]
    assert "ollama" not in found["docker_services"]
    assert "llamacpp" not in context("inference[llamacpp]")["docker_services"]


def _compose(**answers: object) -> dict[str, Any]:
    """The compose file of a project with inference in docker."""
    return load(
        _render(
            "docker-compose.yml.jinja",
            include_inference=True,
            ollama_mode="docker",
            **answers,
        )
    )


def test_the_llamacpp_service_is_llama_server_with_the_chat_flags() -> None:
    found = _compose(inference_engine="llamacpp")
    assert "ollama" not in found["services"]
    service = found["services"]["llamacpp"]
    assert service["image"].startswith("ghcr.io/ggml-org/llama.cpp:server")
    assert {"--jinja", "--metrics", "-np"} <= set(service["command"])
    assert "llamacpp-data" in found["volumes"]
    assert found["services"]["webserver"]["depends_on"]["llamacpp"]


def test_the_llamacpp_service_is_a_router_that_starts_on_llamacpp_model() -> None:
    """Several models, each loaded and freed on request; LLAMACPP_MODEL is
    a preset the router downloads and loads at start, under its own name."""
    found = _compose(inference_engine="llamacpp")
    service = found["services"]["llamacpp"]
    command = service["command"]
    assert command[command.index("--models-max") + 1] == "1"
    assert not {"-hf", "-m", "--alias"} & set(command)
    # A router refuses a folder that is not there; a mount always is.
    folder = command[command.index("--models-dir") + 1]
    mounts = dict(v.split(":")[::-1] for v in service["volumes"])
    assert mounts[folder] in found["volumes"]
    preset_path = command[command.index("--models-preset") + 1]
    mount = next(c for c in service["configs"] if c["target"] == preset_path)
    preset = found["configs"][mount["source"]]["content"]
    assert "load-on-startup = true" in preset
    # Its first model is LLAMACPP_MODEL, defaulted as the setting is (Settings
    # refuses a .env key it does not declare), and the router lists it under
    # that name, the one chat starts on.
    default = re.search(r"^\[\$\{LLAMACPP_MODEL:-(.+)\}\]$", preset, re.M)
    assert default
    settings = _render("app/core/speech_settings.py.jinja", include_inference=True)
    env = _render(
        ".env.example.jinja",
        include_inference=True,
        inference_engine="llamacpp",
        inference_placement="docker",
        ollama_mode="docker",
        ai_providers="llamacpp",
    )
    assert f'LLAMACPP_MODEL: str = "{default[1]}"' in settings
    assert f"\nAI_MODEL={default[1]}\n" in env


def test_the_settings_name_the_engine_and_where_llama_server_is() -> None:
    """In the speech settings beside them, out of config.py's size budget."""

    def config(**answers: object) -> str:
        return _render(
            "app/core/speech_settings.py.jinja",
            include_inference=True,
            inference_engine="llamacpp",
            **answers,
        )

    assert 'INFERENCE_ENGINE: str = "llamacpp"' in config(ollama_mode="host")
    assert '"http://host.docker.internal:8080"' in config(ollama_mode="host")
    assert '"http://llamacpp:8080"' in config(
        ollama_mode="docker", inference_placement="docker"
    )


@pytest.mark.parametrize(
    ("services", "components"),
    [
        (["ai[llamacpp]"], ["inference[ollama]"]),
        (["ai[ollama]"], ["inference[llamacpp]"]),
    ],
)
def test_a_local_provider_needs_the_engine_of_its_name(
    services: list[str], components: list[str]
) -> None:
    from aegis.core.selection import SelectionError, stack_components

    with pytest.raises(SelectionError, match="engine"):
        stack_components(components, services)


def test_a_local_provider_with_its_engine_is_accepted() -> None:
    from aegis.core.selection import stack_components

    assert "inference[llamacpp,docker]" in stack_components(
        ["inference[llamacpp,docker]"], ["ai[llamacpp]"]
    )


def test_an_unnamed_engine_follows_the_local_provider() -> None:
    """The interactive flow asks only the placement: ``inference[docker]``
    beside ``ai[llamacpp]`` is llama.cpp, not the default."""
    from aegis.cli.interactive import clear_all_ai_selections, set_ai_service_config

    set_ai_service_config("ai", providers=["llamacpp"])
    try:
        context = TemplateGenerator(
            "demo",
            ["inference[docker]"],
            selected_services=["ai[pydantic-ai,sqlite,llamacpp]"],
        ).get_template_context()
    finally:
        clear_all_ai_selections()
    assert context[AnswerKeys.INFERENCE_ENGINE] == "llamacpp"
    assert "llamacpp" in context["docker_services"]


def test_a_bare_inference_add_takes_the_providers_engine() -> None:
    """``aegis add inference`` beside ``ai[llamacpp]`` is llama.cpp, as at
    init; a bracket that names the engine still wins."""
    from aegis.core.stack_rules import component_option_answers

    def engine(spec: str, providers: list[str] | None = None) -> str:
        return component_option_answers(spec, providers)[AnswerKeys.INFERENCE_ENGINE]

    assert engine("inference", ["llamacpp"]) == "llamacpp"
    assert engine("inference[ollama]", ["llamacpp"]) == "ollama"
    assert engine("inference") == "ollama"


def test_adding_a_provider_keeps_the_installed_engine() -> None:
    """``aegis add-service ai[llamacpp]`` on an Ollama project is refused."""
    from aegis.core.stack_rules import local_engine_rule

    assert local_engine_rule(["llamacpp"], "ollama")
    assert local_engine_rule(["ollama", "openai"], "ollama") is None


def test_the_component_runs_with_no_chat_server() -> None:
    """``inference[no_chat,...]``: its other servers, and no engine's
    container, volume or dependency."""
    context = TemplateGenerator(
        "demo", ["inference[no_chat,docker,embeddings]"]
    ).get_template_context()
    assert context[AnswerKeys.INFERENCE_ENGINE] == "no_chat"
    assert context["docker_services"][-1] == "embeddings"
    assert "no_chat" not in context["docker_services"]

    found = _compose(inference_engine="no_chat", inference_embeddings="embeddings")
    assert "embeddings" in found["services"]
    assert {"ollama", "llamacpp", "no_chat"}.isdisjoint(found["services"])
    assert "no_chat" not in found["services"]["webserver"].get("depends_on", {})
    assert not [v for v in found["volumes"] if v.startswith("no_chat")]


@pytest.mark.parametrize(
    "component", ["inference[no_chat]", "inference[no_chat,docker]"]
)
def test_a_component_that_runs_no_server_is_refused(component: str) -> None:
    from aegis.core.selection import SelectionError, check_components

    with pytest.raises(SelectionError, match="no_chat"):
        check_components(component)


@pytest.mark.parametrize("server", ["embeddings", "kokoro_fastapi", "speaches"])
def test_no_chat_beside_another_server_builds(server: str) -> None:
    from aegis.core.selection import check_components

    assert f"inference[no_chat,{server}]" in check_components(
        f"inference[no_chat,{server}]"
    )


def test_a_local_provider_has_nothing_to_chat_with_without_a_chat_server() -> None:
    from aegis.core.selection import SelectionError, stack_components
    from aegis.core.stack_rules import local_engine_rule

    with pytest.raises(SelectionError, match="engine"):
        stack_components(["inference[no_chat]"], ["ai[ollama]"])
    assert local_engine_rule(["openai"], "no_chat") is None


def test_an_engine_change_keeps_the_ai_service_something_to_run_on() -> None:
    """``services.engine_change``, which every ``aegis add inference[...]``
    goes through: a switch moves a local provider, a first add beside one
    of another name is refused, and a RAG that embeds through Ollama is not
    left with nothing to embed with."""
    from aegis.core.services import engine_change

    ai = {"include_ai": True, "ai_providers": "ollama,openai"}
    assert engine_change(ai, {"inference_engine": "llamacpp"}, installed=True) == {
        "ai_providers": "llamacpp,openai"
    }
    # Dropping the chat server never renames a provider after it.
    for installed in (False, True):
        with pytest.raises(ValueError, match="ollama"):
            engine_change(ai, {"inference_engine": "no_chat"}, installed=installed)
    assert engine_change(ai, {"inference_engine": "ollama"}, installed=False) == {}
    assert engine_change({}, {"inference_engine": "no_chat"}, installed=False) == {}

    rag = {
        "include_ai": True,
        "ai_providers": "anthropic",
        "ai_rag": True,
        "ai_rag_embed_server": True,
        "include_inference": True,
        "inference_engine": "ollama",
    }
    with pytest.raises(ValueError, match="embeddings"):
        engine_change(rag, {"inference_engine": "no_chat"}, installed=True)
    took = {"inference_engine": "no_chat", "inference_embeddings": "embeddings"}
    assert engine_change(rag, took, installed=True) == {"ai_providers": "anthropic"}
    keyed = rag | {"ai_providers": "openai"}
    assert engine_change(keyed, {"inference_engine": "no_chat"}, installed=True)


def test_rag_set_to_a_server_the_stack_lacks_is_refused() -> None:
    """``embed_server`` beside an inference component with nothing that
    embeds, and no OpenAI: named so at init, and when the component RAG
    embeds through is removed."""
    from aegis.commands.remove import refuse_stranded_rag
    from aegis.core.selection import SelectionError, stack_components
    from aegis.core.stack_rules import embedder_rule

    rag = {"include_ai": True, "ai_rag": True, "ai_rag_embed_server": True}
    hosted = rag | {"ai_providers": "anthropic"}
    served = {"include_inference": True, "inference_embeddings": "embeddings"}
    assert embedder_rule(hosted) is not None
    assert embedder_rule(hosted | {"include_inference": True}) is None  # Ollama
    assert embedder_rule(hosted | served) is None
    assert embedder_rule(rag | {"ai_providers": "anthropic,openai"}) is None
    assert embedder_rule(hosted | {"ai_rag_embed_server": False}) is None
    assert embedder_rule(hosted | {"include_ai": False}) is None

    with pytest.raises(SelectionError, match="embed"):
        stack_components(["inference[no_chat]"], ["ai[anthropic,rag,embed_server]"])
    with pytest.raises(SelectionError, match="embed"):
        stack_components(["inference[llamacpp]"], ["ai[llamacpp,rag,embed_server]"])
    fine = stack_components(
        ["inference[no_chat,embeddings]"], ["ai[anthropic,rag,embed_server]"]
    )
    assert "inference[no_chat,embeddings]" in fine
    with pytest.raises(SelectionError, match="embed"):  # the engine not named
        stack_components(["inference[docker]"], ["ai[llamacpp,rag,embed_server]"])
    # What the service brings counts: no inference named, Ollama comes.
    assert stack_components(["database"], ["ai[ollama,sqlite,rag,embed_server]"])
    assert stack_components(["database"], ["ai[sqlite,rag,embed_server]"])
    assert stack_components(["inference[llamacpp]"], ["ai[llamacpp,rag]"])

    import typer

    with pytest.raises(typer.Exit):
        refuse_stranded_rag(["inference"], hosted | served, force=False)
    refuse_stranded_rag(["inference"], hosted | served, force=True)
    refuse_stranded_rag(["redis"], hosted | served, force=False)
    keyed = rag | served | {"ai_providers": "openai"}
    refuse_stranded_rag(["inference"], keyed, force=False)
