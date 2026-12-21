"""Every inference engine answers the same questions in the same shapes
(``app.components.inference.engine``): what the server is running, what it
has, and whether it is there. A second engine is a fake server added to
``SERVERS``, not a second set of tests."""

from pathlib import Path
from typing import Any

import httpx
import pytest

from app.components.inference import ENGINES, activity, get_inference_engine
from app.components.inference.engine import (
    BaseInferenceEngine,
    InferenceModel,
    InferenceServerStatus,
    RunningModel,
)
from tests import _fake_llamacpp, _fake_ollama, _fake_splash
from tests._fake_ollama import down, serving
from tests._fake_ollama import engine as _engine

# Each engine's fake server: its name in ``ENGINES`` and the JSON it
# answers per path.
SERVERS = [
    pytest.param("ollama", _fake_ollama.ROUTES, id="ollama"),
    pytest.param("llamacpp", _fake_llamacpp.ROUTES, id="llamacpp"),
    pytest.param("llamacpp", _fake_llamacpp.ROUTER, id="llamacpp-router"),
    pytest.param("splash", _fake_splash.ROUTES, id="splash"),
]
TWO = {"qwen2.5:7b", "llama3.1:8b"}
# What each serves: the models installed, and those loaded. Ollama and a
# llama-server router have two with one loaded; a single-model llama-server
# and Splash, their one.
SERVES = {
    id(_fake_ollama.ROUTES): (TWO, ["qwen2.5:7b"]),
    id(_fake_llamacpp.ROUTES): ({"qwen2.5:7b"}, ["qwen2.5:7b"]),
    id(_fake_llamacpp.ROUTER): (TWO, ["qwen2.5:7b"]),
    id(_fake_splash.ROUTES): ({_fake_splash.MODEL}, [_fake_splash.MODEL]),
}


@pytest.mark.parametrize(("name", "routes"), SERVERS)
class TestTheContract:
    async def test_the_status_carries_the_models_in_neutral_shapes(
        self, name: str, routes: dict[str, Any]
    ) -> None:
        status = await _engine(name, serving(routes)).get_server_status()
        installed, loaded = SERVES[id(routes)]

        assert isinstance(status, InferenceServerStatus)
        assert status.available
        # Splash's API does not say which Splash it is.
        assert bool(status.version) == (name != "splash")
        assert {m.name for m in status.installed_models} == installed
        assert [m.name for m in status.running_models] == loaded
        assert all(isinstance(m, InferenceModel) for m in status.installed_models)
        assert all(isinstance(m, RunningModel) for m in status.running_models)

    async def test_the_models_are_the_installed_ones(
        self, name: str, routes: dict[str, Any]
    ) -> None:
        models = await _engine(name, serving(routes)).fetch_models()

        assert {m.model_id for m in models} == SERVES[id(routes)][0]

    async def test_a_server_that_is_down_is_unavailable_not_an_error(
        self, name: str, routes: dict[str, Any]
    ) -> None:
        assert not (await _engine(name, down).get_server_status()).available

    async def test_a_quiet_turn_says_whether_its_model_is_loading(
        self,
        name: str,
        routes: dict[str, Any],
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        """A turn's silence, explained: its model is in memory and working,
        or still being loaded. A single-model server answers on the model it
        serves, whatever the turn calls it. Down, it says nothing."""
        engine = _engine(name, serving(routes))
        status = await engine.get_server_status()
        # A server of one model answers on it, whatever the turn calls it.
        one = len(SERVES[id(routes)][0]) == 1
        cold = "thinking" if one or not status.can_load_unload else "loading"

        assert await engine.waiting_reason("qwen2.5:7b") == "thinking"
        assert await engine.waiting_reason("llama3.1:8b") == cold
        monkeypatch.chdir(tmp_path)  # no host side starting one here
        assert await _engine(name, down).waiting_reason("qwen2.5:7b") is None

    async def test_a_quiet_turn_costs_one_read(
        self, name: str, routes: dict[str, Any]
    ) -> None:
        """Asked every quiet stretch, it read the whole status (three reads
        on Ollama, two on llama.cpp): it asks one thing, what is loaded, or
        on a server that serves only its one model, whether it is up."""
        asked: list[str] = []
        answer = serving(routes)

        def counted(request: httpx.Request) -> httpx.Response:
            asked.append(request.url.path)
            return answer(request)

        await _engine(name, counted).waiting_reason("qwen2.5:7b")

        assert len(asked) == 1

    async def test_a_move_lands_on_the_activity_tab(
        self, name: str, routes: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        engine = _engine(name, serving(routes))

        async def moved(action: str, model: str) -> None:
            return None

        monkeypatch.setattr(engine, "_move", moved)
        monkeypatch.setattr(activity, "_tracker", activity.ActivityTracker())

        assert await engine.move("load", "qwen2.5:7b")
        assert [e.action for e in activity.get_inference_activity().events()] == [
            "loaded"
        ]

    async def test_only_load_and_unload_are_moves(
        self, name: str, routes: dict[str, Any]
    ) -> None:
        with pytest.raises(ValueError, match="delete"):
            await _engine(name, serving(routes)).move("delete", "m")


def test_callers_get_the_engine_without_naming_its_class() -> None:
    assert isinstance(get_inference_engine(), BaseInferenceEngine)


def test_an_engine_is_had_by_its_name() -> None:
    """The AI service's local providers are named as the engines are."""
    assert get_inference_engine("llamacpp").NAME == "llamacpp"


async def test_a_single_model_server_cannot_move_its_model() -> None:
    """A single-model llama-server's one model is the one it was started
    with: there is no load or unload to offer, and asking for one does
    nothing."""
    engine = _engine("llamacpp", serving(_fake_llamacpp.ROUTES))

    assert not (await engine.get_server_status()).can_load_unload
    assert not await engine.move("unload", "qwen2.5:7b")


async def test_splash_reports_its_one_model_and_what_it_holds() -> None:
    """The model it was started with, once: a further name it answers to
    (``--served-model-name``) is that model, not a second one. Its size is
    its weights; what it holds in memory is the whole engine's."""
    status = await _engine("splash", serving(_fake_splash.ROUTES)).get_server_status()
    [model], [running] = status.installed_models, status.running_models

    assert model.size == 19766936576
    assert model.details.context_length == 1048576
    assert model.capabilities == ["completion", "tools", "vision", "thinking"]
    assert running.size_vram == 25834553344
    assert running.context_length == 1048576


async def test_splash_with_its_weights_released_holds_nothing() -> None:
    """Idle (10 minutes, unless told otherwise) it frees its weights, and
    the next request waits while it restores them: the model is still what
    it serves, in memory no longer, and a quiet turn is loading."""
    routes = _fake_splash.ROUTES | {
        "/status": _fake_splash.ROUTES["/status"] | {"weights": {"released": True}}
    }
    engine = _engine("splash", serving(routes))
    status = await engine.get_server_status()

    assert status.available and status.running_models == []
    assert [m.name for m in status.installed_models] == [_fake_splash.MODEL]
    assert await engine.waiting_reason(_fake_splash.MODEL) == "loading"


@pytest.mark.parametrize(
    ("action", "path"),
    [("load", "/v1/completions"), ("unload", "/v1/memory/release")],
)
async def test_splash_warms_its_model_or_frees_it(action: str, path: str) -> None:
    """It has no load: a one-token completion brings its released weights
    back (as the next chat turn would, without the wait); unload is its own
    release, which frees them now rather than after ``--idle-release``."""
    asked: list[tuple[str, bytes]] = []
    answer = serving(_fake_splash.ROUTES)

    def recorded(request: httpx.Request) -> httpx.Response:
        asked.append((request.url.path, request.content))
        return answer(request)

    engine = _engine("splash", recorded)

    assert (await engine.get_server_status()).can_load_unload
    assert await engine.move(action, _fake_splash.MODEL)
    [body] = [b for p, b in asked if p == path]
    if action == "load":
        assert b'"max_tokens":1' in body


async def test_splash_busy_keeps_its_weights() -> None:
    """It releases only while idle (409 otherwise): the move did not happen."""

    def busy(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/memory/release":
            return httpx.Response(409, json={"error": {"code": "engine_busy"}})
        return serving(_fake_splash.ROUTES)(request)

    assert not await _engine("splash", busy).move("unload", _fake_splash.MODEL)


@pytest.mark.parametrize(("setting", "window"), [(131072, 131072), (0, 1048576)])
async def test_chat_runs_splash_at_the_window_it_is_set_to(
    monkeypatch: pytest.MonkeyPatch, setting: int, window: int
) -> None:
    """Splash holds as much as the model takes (a million tokens of Qwen4);
    chat sizes its history to ``SPLASH_CONTEXT``, up to that, and the
    catalog has it whether or not the weights are in memory."""
    from app.core.config import settings

    monkeypatch.setattr(settings, "SPLASH_CONTEXT", setting)
    engine = _engine("splash", serving(_fake_splash.ROUTES))

    assert await engine.fit_context([_fake_splash.MODEL]) == {
        _fake_splash.MODEL: window
    }


@pytest.mark.parametrize("action", ["load", "unload"])
async def test_a_llama_server_router_moves_a_model_by_name(action: str) -> None:
    """A router (``--models-dir``) loads and frees its models on request,
    as Ollama does: the pages offer the buttons."""
    asked: list[tuple[str, bytes]] = []
    answer = serving(_fake_llamacpp.ROUTER)

    def recorded(request: httpx.Request) -> httpx.Response:
        asked.append((request.url.path, request.content))
        return answer(request)

    engine = _engine("llamacpp", recorded)

    assert (await engine.get_server_status()).can_load_unload
    assert await engine.move(action, "llama3.1:8b")
    assert (f"/models/{action}", b'{"model":"llama3.1:8b"}') in asked


async def test_a_router_reports_the_context_a_model_was_trained_for() -> None:
    """A router knows each model's trained context, and where it found it;
    not its size until loaded, so the size stays the unknown 0."""
    status = await _engine(
        "llamacpp", serving(_fake_llamacpp.ROUTER)
    ).get_server_status()
    model = next(m for m in status.installed_models if m.name == "llama3.1:8b")

    assert status.version == "b12110-cd959bae9"
    assert model.details.context_length == 131072
    assert model.details.format == "gguf"
    assert model.size == 0


async def test_a_router_says_what_a_loaded_model_can_do_and_never_loads_one_to_ask() -> (
    None
):
    """A router's own ``/props`` says nothing of a model: a loaded one's
    come from its props by name. An unloaded one's are unknown (None), not
    asked, since asking would load it."""
    asked: list[str] = []
    answer = serving(_fake_llamacpp.ROUTER)

    def recorded(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        return answer(request)

    models = await _engine("llamacpp", recorded).fetch_models()
    can = {m.name: m.capabilities for m in models}

    assert can[_fake_llamacpp.MODEL] is not None
    assert "tools" in can[_fake_llamacpp.MODEL]
    assert can[_fake_llamacpp.OTHER] is None
    assert not [url for url in asked if "llama3.1" in url]


async def test_a_router_never_loads_a_model_freed_while_it_reads() -> None:
    """Listed loaded, then freed (an unload) before its props are asked: the
    ask must not load it again (``autoload=false``), and the read stands,
    that model's capabilities unknown."""
    answer = serving(_fake_llamacpp.ROUTER)
    asked: list[str] = []

    def freed(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        if request.url.params.get("model"):
            return httpx.Response(400, json={"error": "model is not loaded"})
        return answer(request)

    engine = _engine("llamacpp", freed)
    status = await engine.get_server_status()
    can = {m.name: m.capabilities for m in await engine.fetch_models()}

    assert status.available
    assert can[_fake_llamacpp.MODEL] is None
    assert all("autoload=false" in url for url in asked if "model=" in url)


async def test_llama_server_reports_what_the_ollama_shaped_list_leaves_empty() -> None:
    """Size, context and quantization come from ``data[].meta``, not from
    the Ollama-shaped ``models`` list beside it, whose fields are empty."""
    status = await _engine(
        "llamacpp", serving(_fake_llamacpp.ROUTES)
    ).get_server_status()
    model = status.installed_models[0]

    assert status.version == "b6700-cd959bae9"
    assert model.size == 4683073952
    assert model.details.context_length == 131072
    assert model.details.quantization_level == "Q4_K - Medium"
    assert model.details.parameter_size == "7.6B"
    assert "tools" in model.capabilities
    assert status.running_models[0].context_length == 32768


def test_an_engine_is_titled_with_the_version_it_reports() -> None:
    """A release number reads ``v0.5.7``; llama.cpp's build is its own."""
    from app.components.inference import ENGINES

    assert ENGINES["ollama"].titled("0.5.7") == "Ollama v0.5.7"
    assert ENGINES["llamacpp"].titled("b6700-cd959bae9") == "llama.cpp b6700-cd959bae9"
    assert ENGINES["ollama"].titled(None) == "Ollama"


async def test_with_no_chat_server_no_one_is_asked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``inference[no_chat]``: the component's other servers only. Every
    caller still gets an engine; it holds nothing and reaches no server."""
    from app.components.inference.engine import NoEngine

    _fake_ollama.no_chat(monkeypatch)
    engine = get_inference_engine()

    assert isinstance(engine, NoEngine) and not engine.SERVES
    assert NoEngine.NAME not in ENGINES
    assert not (await engine.get_server_status()).available
    assert await engine.fetch_models() == []
    assert not await engine.move("load", "m")
    assert await engine.waiting_reason("m") is None


async def test_an_engine_too_old_for_a_models_family_says_so_before_it_serves(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A model family newer than the installed engine failed only at serve,
    after its weights downloaded: the engine says which version the family
    needs first, comparing releases as numbers (1.10 is past 1.9)."""
    from app.components.inference.splash import SplashEngine

    def installed(version: str) -> None:
        async def said(cls: type[SplashEngine]) -> str:
            return version

        monkeypatch.setattr(SplashEngine, "installed_version", classmethod(said))

    monkeypatch.setattr(SplashEngine, "NEEDS", {"family-2": "1.9.0"})
    installed("1.7.7")

    refused = await SplashEngine.cannot_serve("owner/Family-2-30B-4bit")
    assert refused is not None
    assert "1.9.0" in refused and SplashEngine.UPGRADE in refused
    assert await SplashEngine.cannot_serve("owner/Other-30B-4bit") is None

    for passes in ("1.10.0", "dev"):  # past it, or no release to compare
        installed(passes)
        assert await SplashEngine.cannot_serve("owner/Family-2-30B-4bit") is None


async def test_splash_says_its_version_from_its_own_binary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its HTTP API says no version: ``splash --version`` does, where it is
    installed; elsewhere (a container) there is none to say."""
    from app.components.inference.splash import SplashEngine

    binary = tmp_path / "splash"
    binary.write_text("#!/bin/sh\necho 'Splash 1.9.2'\n")
    binary.chmod(0o755)
    monkeypatch.chdir(tmp_path)  # no release said by a host side here
    monkeypatch.setenv("PATH", str(tmp_path))
    assert await SplashEngine.installed_version() == "1.9.2"

    binary.write_text("#!/bin/sh\necho 'usage: splash 2.0'\nexit 2\n")
    assert await SplashEngine.installed_version() is None

    monkeypatch.setenv("PATH", str(tmp_path / "nowhere"))
    assert await SplashEngine.installed_version() is None
