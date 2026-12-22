"""``inference``: the speech server as it answers, a line said into an MP3,
and its model unloaded or reloaded; the hearing server as it answers, and
a model of its loaded or unloaded; the clients the inference API and their
Overseer pages call, faked here."""

from pathlib import Path
import struct
from typing import Any

import pytest

from app.core import hearing_server, speech_server
from tests._cli import invoke
from tests._fake_ollama import (
    ARRIVING,
    HEARING_READY,
    PARAKEET,
    RUNNING,
    SHELF,
    SPEECH_READY,
    hearing,
    metered,
    serve,
    shelved,
    speaking,
)
from tests._speech_server import HALFWAY, HALFWAY_SAID, WHISPER


@pytest.fixture(autouse=True)
def llama_reads_all(monkeypatch: pytest.MonkeyPatch) -> None:
    """The fake models here are none llama.cpp would load, where it is
    installed (``ollama_library.llama_reads`` has its own tests)."""
    from app.components.inference import ollama_library

    monkeypatch.setattr(ollama_library, "llama_reads", lambda blob: True)


def test_speech_says_what_the_server_reports(monkeypatch: pytest.MonkeyPatch) -> None:
    closed = SPEECH_READY.model_copy(
        update={"closed": ["ALLOW_DEV_UNLOAD"], "threads": 12}
    )
    speaking(monkeypatch, closed)

    result = invoke(["inference", "speech"])

    assert result.exit_code == 0
    assert "Voices: 2" in result.output
    assert "Threads: 12" in result.output
    assert "General American, female: af_heart" in result.output
    assert "ALLOW_DEV_UNLOAD=true" in result.output


def test_speak_writes_the_line_into_a_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    said = speaking(monkeypatch)
    out = tmp_path / "hello.mp3"

    result = invoke(["inference", "speak", "Hi.", "-v", "bm_george", "-o", str(out)])

    assert result.exit_code == 0
    assert out.read_bytes() == b"ID3"
    assert said == [("say", "Hi.", "bm_george")]


@pytest.mark.parametrize("action", speech_server.ACTIONS)
def test_speech_model_moves_it(monkeypatch: pytest.MonkeyPatch, action: str) -> None:
    done = speaking(monkeypatch)

    assert invoke(["inference", "speech-model", action]).exit_code == 0
    assert done == [("move", action)]


def test_without_a_server_it_says_how_to_set_one() -> None:
    result = invoke(["inference", "speech"])

    assert result.exit_code == 1
    assert "SPEECH_BASE_URL" in result.output


def test_hearing_says_what_it_holds_and_what_is_in_memory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hearing(
        monkeypatch,
        HEARING_READY.model_copy(update={"models": [PARAKEET, WHISPER]}),
    )

    result = invoke(["inference", "hearing"])

    assert result.exit_code == 0
    assert f"{PARAKEET} (in memory)" in result.output
    assert f"{WHISPER}\n" in result.output


def test_hearing_fetching_its_first_model_says_that_not_to_start_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = {"available": False, "models": [], "fetching": {PARAKEET: HALFWAY}}
    hearing(monkeypatch, HEARING_READY.model_copy(update=first))

    result = invoke(["inference", "hearing"])

    assert result.exit_code == 1
    assert f"speaches is downloading its model ({HALFWAY_SAID})" in result.output
    assert "Start it" not in result.output


@pytest.mark.parametrize("action", hearing_server.ACTIONS)
def test_hearing_model_moves_it(monkeypatch: pytest.MonkeyPatch, action: str) -> None:
    done = hearing(monkeypatch)

    assert invoke(["inference", "hearing-model", action, PARAKEET]).exit_code == 0
    assert done == [("move", action, PARAKEET)]


def test_without_a_hearing_server_it_says_how_to_set_one() -> None:
    result = invoke(["inference", "hearing"])

    assert result.exit_code == 1
    assert "HEARING_BASE_URL" in result.output


def test_link_ollama_links_its_models_into_the_router_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Into ``LLAMACPP_MODELS_DIR``, from ``OLLAMA_MODELS``; and it says how
    to serve the folder (``make llama``)."""
    from app.core.config import settings
    from tests._fake_ollama import pulled

    pulled(tmp_path / "ollama", "registry.ollama.ai/library/qwen", "7b", b"GGUF")
    monkeypatch.setattr(settings, "OLLAMA_MODELS", str(tmp_path / "ollama"))
    monkeypatch.setattr(settings, "LLAMACPP_MODELS_DIR", str(tmp_path / "models"))

    result = invoke(["inference", "link-ollama"])

    assert result.exit_code == 0
    assert (tmp_path / "models" / "qwen-7b.gguf").is_symlink()
    assert "qwen-7b" in result.output
    assert "make llama" in result.output


def test_link_ollama_without_ollama_says_where_it_looked(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from app.core.config import settings

    monkeypatch.setattr(settings, "OLLAMA_MODELS", str(tmp_path / "none"))

    result = invoke(["inference", "link-ollama"])

    assert result.exit_code != 0
    assert "OLLAMA_MODELS" in result.output


def _became(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Each argv this process would have become (``os.execvp``)."""
    import os

    became: list[list[str]] = []
    monkeypatch.setattr(os, "execvp", lambda path, argv: became.append(argv))
    return became


def _serve_llama(monkeypatch: pytest.MonkeyPatch, **values: object) -> list[list[str]]:
    """``make llama`` with these settings, on port 8090: the argv it became."""
    from app.components.inference.llamacpp import LlamaCppEngine
    from app.core.config import settings

    for name, value in values.items():
        monkeypatch.setattr(settings, name, value)
    monkeypatch.setattr(
        LlamaCppEngine,
        "configured_url",
        classmethod(lambda cls: "http://localhost:8090"),
    )
    became = _became(monkeypatch)
    assert invoke(["inference", "llama"]).exit_code == 0
    return became


def test_llama_links_ollama_then_becomes_the_router(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``make llama``: Ollama's models linked in, then the process becomes a
    llama-server router over the folder, on LLAMACPP_BASE_URL's port, at
    LLAMACPP_CONTEXT, with LLAMACPP_ARGS; its terminal is the server's."""
    from tests._fake_ollama import pulled

    pulled(tmp_path / "ollama", "registry.ollama.ai/library/qwen", "7b", b"GGUF")
    became = _serve_llama(
        monkeypatch,
        OLLAMA_MODELS=str(tmp_path / "ollama"),
        LLAMACPP_MODELS_DIR=str(tmp_path / "models"),
        LLAMACPP_CONTEXT=65536,
        LLAMACPP_ARGS="-np 2 -kvu",
    )

    assert (tmp_path / "models" / "qwen-7b.gguf").is_symlink()
    assert became == [
        [
            "llama-server",
            "--models-dir",
            str(tmp_path / "models"),
            "--jinja",
            "-c",
            "65536",
            "--metrics",
            "--models-max",
            "1",
            "--port",
            "8090",
            "-np",
            "2",
            "-kvu",
        ]
    ]


def _gguf(path: Path, mtp_layers: int | None) -> None:
    """A GGUF header, declaring MTP layers when ``mtp_layers`` is given
    (``<arch>.nextn_predict_layers``, a uint32)."""
    key = b"qwen.nextn_predict_layers"
    meta = (
        b""
        if mtp_layers is None
        else (struct.pack("<Q", len(key)) + key + struct.pack("<II", 4, mtp_layers))
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"GGUF" + meta + b"tokenizer.ggml.tokens")


def test_llama_drafts_ahead_only_with_models_that_have_an_mtp_head(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """MTP drafting is a per-model preset: the flag on a model without the
    head fails its load ("model doesn't contain MTP layers"), so set for
    every model it took Inkling down (2026-12-06). A tagged name is left
    out: llama.cpp upper-cases a preset's tag, listing it a second time."""
    models = tmp_path / "models"
    _gguf(models / "qwen3.8:27b.gguf", 1)
    _gguf(models / "qwen3.9.gguf", 1)
    _gguf(models / "inkling.gguf", None)
    _gguf(models / "flat.gguf", 0)
    _gguf(models / "qwen4" / "Qwen4-Q4-00001-of-00002.gguf", 1)
    _gguf(models / "qwen4" / "Qwen4-Q4-00002-of-00002.gguf", None)
    became = _serve_llama(
        monkeypatch,
        OLLAMA_MODELS=str(tmp_path / "no-ollama"),
        LLAMACPP_MODELS_DIR=str(models),
        LLAMACPP_ARGS="",
        LLAMACPP_MTP_DRAFTS=2,
    )

    preset = models / ".mtp.ini"
    assert became[0][-2:] == ["--models-preset", str(preset)]
    assert preset.read_text() == (
        "[qwen3.9]\nspec-type = draft-mtp\nspec-draft-n-max = 2\n\n"
        "[qwen4]\nspec-type = draft-mtp\nspec-draft-n-max = 2\n"
    )


def test_llama_without_ollama_serves_the_folder_alone(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An install that only ever picks llama.cpp has no Ollama: the folder
    (made if new) and llama.cpp's own downloads are the list."""
    from app.core.config import settings

    became = _serve_llama(
        monkeypatch,
        OLLAMA_MODELS=str(tmp_path / "none"),
        LLAMACPP_MODELS_DIR=str(tmp_path / "models"),
    )
    assert (tmp_path / "models").is_dir() and became
    # Unset, it still starts with what chat needs of it.
    assert type(settings).model_fields["LLAMACPP_ARGS"].default == "-fa on -np 2 -kvu"


@pytest.mark.parametrize(
    ("system", "nvidia", "argv"),
    [
        ("Darwin", None, ["bash", "start-gpu_mac.sh"]),
        ("Linux", "/usr/bin/nvidia-smi", ["bash", "start-gpu.sh"]),
        ("Linux", None, ["bash", "start-cpu.sh"]),
        (
            "Windows",
            "nvidia-smi.exe",
            ["powershell", "-ExecutionPolicy", "Bypass", "-File", "start-gpu.ps1"],
        ),
        (
            "Windows",
            None,
            ["powershell", "-ExecutionPolicy", "Bypass", "-File", "start-cpu.ps1"],
        ),
    ],
)
def test_kokoro_runs_the_checkouts_start_script(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    system: str,
    nvidia: str | None,
    argv: list[str],
) -> None:
    """``make kokoro``: from SPEECH_SERVER_DIR, the machine's own script, on
    its GPU where it has one (a Mac's, or NVIDIA's), on SPEECH_BASE_URL's
    port, with the two flags the Overseer reads it by; out of this project's
    venv, which its own ``uv`` would install into."""
    import os
    import platform
    import shutil

    from app.core.config import settings

    (tmp_path / argv[-1]).write_text("")
    monkeypatch.setattr(settings, "SPEECH_SERVER_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "SPEECH_BASE_URL", "http://localhost:8890/v1")
    monkeypatch.setattr(platform, "system", lambda: system)
    monkeypatch.setattr(shutil, "which", lambda name: nvidia)
    monkeypatch.setenv("VIRTUAL_ENV", "/project/.venv")
    ran: list[object] = []
    monkeypatch.setattr(os, "chdir", lambda path: ran.append(path))
    monkeypatch.setattr(
        os, "execvpe", lambda path, args, env: ran.extend([path, args, env])
    )

    assert invoke(["inference", "kokoro"]).exit_code == 0
    folder, path, args, env = ran
    assert (folder, path, args) == (tmp_path, argv[0], argv)
    assert isinstance(env, dict) and "VIRTUAL_ENV" not in env
    assert (env["PORT"], env[speech_server.DEV], env[speech_server.DEBUG]) == (
        "8890",
        "true",
        "true",
    )


def test_kokoro_without_a_checkout_says_how_to_get_one(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from app.core.config import settings

    monkeypatch.setattr(settings, "SPEECH_SERVER_DIR", str(tmp_path / "none"))

    result = invoke(["inference", "kokoro"])

    assert result.exit_code != 0
    assert "SPEECH_SERVER_DIR" in result.output and "git clone" in result.output


def test_mlx_audio_without_its_host_says_where_it_comes_from(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A stack without the AI service's voice has no host script to run."""
    from app.cli import inference

    monkeypatch.setattr(inference, "MLX_AUDIO_HOST", tmp_path / "none.py")

    result = invoke(["inference", "mlx-audio"])

    assert result.exit_code != 0
    assert "ai[voice]" in result.output


def test_status_lists_every_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    """``inference status`` shows each engine as Overseer's overview does,
    and says where one reports no memory rather than print 0."""
    serve(monkeypatch)
    speaking(
        monkeypatch,
        SPEECH_READY.model_copy(update={"closed": ["ENABLE_DEBUG_ENDPOINTS"]}),
    )

    result = invoke(["inference", "status"])

    assert result.exit_code == 0, result.output
    assert "Ollama" in result.output and RUNNING.name in result.output
    assert "4.2 GB" in result.output
    assert speech_server.NAME in result.output
    assert "ENABLE_DEBUG_ENDPOINTS=true" in result.output
    assert "aegis add inference[llamacpp]" in result.output


def _llama_holding(
    monkeypatch: pytest.MonkeyPatch, names: list[str]
) -> list[tuple[str, str]]:
    """A llama.cpp router holding ``names``; what it was asked to move."""
    from app.components.inference.engine import InferenceServerStatus, RunningModel
    from app.components.inference.llamacpp import LlamaCppEngine

    moved: list[tuple[str, str]] = []

    async def status(self: LlamaCppEngine) -> InferenceServerStatus:
        held = [RunningModel(name=n, model=n, size=0) for n in names]
        return InferenceServerStatus(available=True, running_models=held)

    async def move(self: LlamaCppEngine, action: str, name: str) -> bool:
        moved.append((action, name))
        return True

    monkeypatch.setattr(LlamaCppEngine, "get_server_status", status)
    monkeypatch.setattr(LlamaCppEngine, "move", move)
    return moved


def test_llama_unload_frees_every_model_it_holds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    moved = _llama_holding(monkeypatch, ["qwen3-coder:30b", "qwen3.8:27b"])

    result = invoke(["inference", "llama-unload"])

    assert result.exit_code == 0
    assert moved == [("unload", "qwen3-coder:30b"), ("unload", "qwen3.8:27b")]


def test_llama_unload_with_nothing_loaded_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    moved = _llama_holding(monkeypatch, [])

    result = invoke(["inference", "llama-unload"])

    assert result.exit_code == 0
    assert moved == []
    assert "Nothing loaded" in result.output


def _followed(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """What ``inference splash`` runs, without running it: the engine its
    host side keeps on the selection (``restart.follow``) and its serve
    command for a model. Splash itself installed (``which``)."""
    import shutil

    from app.components.inference import restart

    followed: list[Any] = []

    async def follow(engine: Any, command: Any) -> None:
        followed.append((engine, command))

    monkeypatch.setattr(restart, "follow", follow)
    monkeypatch.setattr(shutil, "which", lambda name: f"/opt/{name}")
    return followed


def test_splash_serves_the_selected_model_where_the_app_reaches_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``make splash``: Splash on SPLASH_BASE_URL's port, with SPLASH_ARGS as
    typed, accepting the Host a container asks for: Splash refuses one it
    was not started accepting (403), and from a container the app asks for
    ``host.docker.internal``. Which model is the selection's, kept by its
    host side (``restart``), SPLASH_MODEL unless one is chosen."""
    from app.components.inference.splash import SplashEngine
    from app.core.config import settings

    monkeypatch.setattr(settings, "SPLASH_MODEL", "owner/repo:Q4")
    monkeypatch.setattr(settings, "SPLASH_ARGS", "--idle-release 1h")
    monkeypatch.setattr(
        SplashEngine, "configured_url", classmethod(lambda cls: "http://localhost:8097")
    )
    followed = _followed(monkeypatch)

    assert invoke(["inference", "splash"]).exit_code == 0
    [(engine, command)] = followed
    assert engine is SplashEngine
    assert command("owner/chosen:Q8") == [
        "splash",
        "serve",
        "--model",
        "owner/chosen:Q8",
        "--port",
        "8097",
        "--allowed-host",
        "host.docker.internal",
        "--idle-release",
        "1h",
    ]


def test_splash_refuses_a_model_it_is_too_old_for_before_it_downloads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Started on a model family newer than it, Splash downloaded the
    weights and failed at serve: its host side refuses first
    (``restart.servable``), and the command says why, how to upgrade."""
    from app.components.inference import restart

    _followed(monkeypatch)

    async def refuses(engine: Any, command: Any) -> None:
        raise restart.CannotServeError("owner/new is too new")

    monkeypatch.setattr(restart, "follow", refuses)

    result = invoke(["inference", "splash"])

    assert result.exit_code == 1
    assert "owner/new is too new" in result.output


def test_splash_not_installed_says_how_to_get_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import shutil

    from app.core.config import settings

    monkeypatch.setattr(settings, "SPLASH_MODEL", "owner/repo:Q4")
    followed = _followed(monkeypatch)
    monkeypatch.setattr(shutil, "which", lambda name: None)

    result = invoke(["inference", "splash"])

    assert result.exit_code == 1 and followed == []
    assert "brew install" in result.output


def test_mlx_audio_serves_where_the_app_reaches_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``make mlx-audio``: this process becomes mlx-audio's server, on
    MLX_AUDIO_BASE_URL's port (else its own), through the host's launcher
    (it takes a clone's clip inline); it loads Qwen3-TTS at the first line
    asked."""

    from app.cli import inference
    from app.core.config import settings

    host = tmp_path / "mlx_audio_host.py"  # it ships with ai[voice] alone
    host.write_text("")
    monkeypatch.setattr(inference, "MLX_AUDIO_HOST", host)
    # Pinned: a release fetched at a restart changed what it refuses, mid-use.
    assert "==" in inference.MLX_AUDIO_PACKAGE
    became = _became(monkeypatch)
    for url, port in (("http://localhost:8891/v1", "8891"), (None, "8881")):
        monkeypatch.setattr(settings, "MLX_AUDIO_BASE_URL", url)

        assert "==" in inference.MLX_AUDIO_PACKAGE
        assert invoke(["inference", "mlx-audio"]).exit_code == 0
        assert became.pop() == [
            "uvx",
            "--python",
            "3.12",
            "--from",
            inference.MLX_AUDIO_PACKAGE,
            "python",
            str(inference.MLX_AUDIO_HOST),
            "--port",
            port,
        ]


def test_metrics_says_the_engines_figures_as_overseer_does(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests import _fake_splash

    metered(monkeypatch, "splash", _fake_splash.ROUTES)

    said = invoke(["inference", "metrics"]).output
    every = invoke(["inference", "metrics", "--all"]).output

    assert "Writing: 131 tok/s" in said and "Cache hits: 94.7%" in said
    assert "Prompt cache" in said and "Cancelled: 10" in said
    assert "splash_requests_cancelled_total" not in said
    assert "splash_requests_cancelled_total: 10" in every


def test_metrics_where_the_engine_gives_none_says_which_do(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests import _fake_ollama

    metered(monkeypatch, "ollama", _fake_ollama.ROUTES)

    result = invoke(["inference", "metrics"])

    assert result.exit_code != 0
    assert "Ollama gave no metrics" in result.output


@pytest.mark.parametrize("action", ["load", "unload"])
def test_model_moves_the_text_engines_model(
    monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    from tests._fake_ollama import FakeClient

    serve(monkeypatch)
    monkeypatch.setattr(FakeClient, "calls", [])

    assert invoke(["inference", "model", action, RUNNING.name]).exit_code == 0
    assert FakeClient.calls == [(action, RUNNING.name)]


def test_model_says_when_the_engine_refuses(monkeypatch: pytest.MonkeyPatch) -> None:
    from tests._fake_ollama import FakeClient

    serve(monkeypatch)
    monkeypatch.setattr(FakeClient, "loaded", False)

    result = invoke(["inference", "model", "load", RUNNING.name])

    assert result.exit_code != 0
    assert "could not load" in result.output


def test_models_are_those_here_and_the_ones_it_suggests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shelved(monkeypatch, ARRIVING)

    said = invoke(["inference", "models"]).output

    assert "qwen2.5:7b: 18.6 GB (serving)" in said
    assert "owner/Next-4bit: downloading, 953.7 MB of 8.4 GB" in said
    assert "owner/Huge-4bit" in said and "May not fit the disk" in said


def test_search_finds_models_or_says_why_not(monkeypatch: pytest.MonkeyPatch) -> None:
    shelved(monkeypatch, SHELF)
    found = invoke(["inference", "search", "found"]).output
    assert "owner/Found-4bit" in found
    assert "released Dec 19, 2026, updated Dec 20, 2026" in found
    down = invoke(["inference", "search", "down"])
    assert down.exit_code == 1 and "did not answer" in down.output


def test_a_download_is_watched_until_it_is_here(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.cli import inference
    from app.components.inference import library
    from app.components.inference.library import Held

    asked = shelved(monkeypatch, SHELF)
    here = SHELF.model_copy(update={"held": [Held(model="owner/Next-4bit", size=9)]})
    shelves = iter([SHELF, ARRIVING, here])

    async def read(engine: object) -> object:
        return next(shelves)

    monkeypatch.setattr(library, "read", read)
    monkeypatch.setattr(inference, "WATCH_SECONDS", 0)

    result = invoke(["inference", "download", "owner/Next-4bit"])

    assert result.exit_code == 0 and asked == [("fetch", "owner/Next-4bit")]
    assert "953.7 MB of 8.4 GB" in result.output and "on this machine" in result.output


def test_the_library_says_what_it_will_not_do(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = shelved(monkeypatch, SHELF)
    assert invoke(["inference", "remove", SHELF.serving]).exit_code == 1
    assert invoke(["inference", "remove", "owner/Here-4bit"]).exit_code == 0
    assert asked == [("remove", "owner/Here-4bit")]

    shelved(monkeypatch, None)
    assert "not running" in invoke(["inference", "models"]).output


def test_a_download_cancelled_elsewhere_ends_the_watch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Another model's failed removal is not this download's."""
    from app.cli import inference
    from app.components.inference import library
    from app.components.inference.library import Failed

    shelved(monkeypatch, SHELF)
    other = Failed(model="owner/Other", action="remove", why="not this one")
    shelves = iter([SHELF, ARRIVING.model_copy(update={"failed": other})])

    async def read(engine: object) -> object:
        return next(shelves, SHELF)

    monkeypatch.setattr(library, "read", read)
    monkeypatch.setattr(inference, "WATCH_SECONDS", 0)

    result = invoke(["inference", "download", "owner/Next-4bit"])

    assert result.exit_code == 1 and "was cancelled" in result.output
    assert "not this one" not in result.output
