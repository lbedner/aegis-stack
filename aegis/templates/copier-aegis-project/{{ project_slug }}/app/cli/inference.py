"""Inference commands, on the engines the component tracks, as Overseer >
Inference and the inference API:

- ``inference status`` - every engine: what it holds, its memory, who runs
  on it, and how to add one the app lacks (``inference.overview``).
- ``inference metrics [--all]`` - the text engine's own figures (its
  ``/metrics``), by concern; with ``--all``, every series it gave.
- ``inference model load|unload MODEL`` - the text engine's model warmed
  into memory before a call needs it, or freed.
- ``inference models`` - the models on the text engine's machine, and those it
  suggests; ``inference search QUERY`` finds more on Hugging Face.
- ``inference download|cancel|remove MODEL`` - one of them, while the engine
  keeps serving (``llm use MODEL`` then switches to it).
- ``inference speech`` - what it reports, and its voices by accent and gender.
- ``inference speak "a line" -v af_heart`` - the line said, into an MP3.
- ``inference speech-model unload|reload`` - its model out of memory, or back.
- ``inference hearing`` - the hearing server's models, and those in memory.
- ``inference hearing-model load|unload MODEL`` - a hearing model into
  memory, or out.
- ``inference link-ollama`` - Ollama's GGUF models into llama-server's
  ``--models-dir`` (``app.components.inference.ollama_library``).
- ``inference llama`` - that folder served by a llama-server router, here
  (``make llama``).
- ``inference llama-unload`` - every model it holds out of memory
  (``make llama-unload``).
- ``inference splash`` - Splash serving the selected model, else
  ``SPLASH_MODEL``, here, following the selection (``make splash``).
- ``inference kokoro`` - Kokoro-FastAPI served from its checkout, here
  (``make kokoro``).
- ``inference mlx-audio`` - mlx-audio, which speaks Qwen3-TTS, here
  (``make mlx-audio``).
"""

import asyncio
import os
from pathlib import Path
import platform
import shutil
from types import ModuleType
from typing import Annotated
from urllib.parse import urlsplit

import typer

from app.cli import theme
from app.components.inference import (
    get_inference_engine,
    inference_engine_class,
    library,
    metrics,
    overview,
    restart,
)
from app.components.inference.engine import BaseInferenceEngine
from app.components.inference.library import Action, LibraryError, Offer, Shelf
from app.components.inference.llamacpp import (
    LlamaCppEngine,
    mtp_preset,
    router_command,
)
from app.components.inference.ollama_library import link_ollama as link
from app.components.inference.ollama_library import pulled_here
from app.components.inference.splash import TAP, SplashEngine, serve_command
from app.core import hearing_server, mlx_audio_server, speech_server
from app.core.config import settings
from app.core.formatting import format_bytes, format_date

app = typer.Typer(
    name="inference",
    help="The local inference engines: their status, the speech and hearing servers, and llama.cpp's models.",
    no_args_is_help=True,
)


@app.command()
async def status() -> None:
    """Every engine: what it holds, its memory, and who runs on it."""
    found = await overview.current_overview(serving=False)
    for row in found.engines:
        said = theme.good if row.available else theme.warn
        where = f" at {row.url}" if row.url else ""
        said(f"{row.name} ({row.job}){where}")
        if row.busy:
            typer.echo(f"  State: {overview.DOWNLOADING}")
        typer.echo(f"  Loaded: {overview.holds_said(row)}")
        typer.echo(f"  Memory: {overview.memory_said(row)}")
        typer.echo(f"  Used by: {overview.used_by_said(row)}")
    typer.echo(f"{overview.REPORTED}: {overview.total_said(found)}")
    for engine in found.to_add:
        typer.echo(f"Add {engine.name} ({engine.job}): {engine.how} {engine.command}")


@app.command("metrics")
async def engine_metrics(
    every: Annotated[
        bool, typer.Option("--all", help="Every series it gave, by name.")
    ] = False,
) -> None:
    """The text engine's own figures: speed, prompt cache, requests, memory."""
    engine = get_inference_engine()
    found = await engine.metrics()
    if found is None:
        theme.fail(metrics.NONE.format(engine=engine.LABEL))
    theme.good(f"{engine.LABEL} at {engine.base_url}")
    for figure in metrics.headline(found):
        typer.echo(f"  {figure['label']}: {figure['value']} ({figure['caption']})")
    for title, rows in metrics.cards(found).items():
        typer.echo(title)
        for label, value in rows:
            typer.echo(f"  {label}: {value}")
    if every:
        typer.echo(f"Every metric ({len(found.every)})")
        for name, value in metrics.every(found):
            typer.echo(f"  {name}: {value}")


@app.command("model")
async def text_model(
    action: Annotated[str, typer.Argument(help="load or unload")],
    model: Annotated[str, typer.Argument(help="One of the engine's models.")],
) -> None:
    """Warm the text engine's model into memory, or free it."""
    engine = get_inference_engine()
    try:
        moved = await engine.move(action, model)
    except ValueError as exc:
        theme.fail(str(exc))
    if not moved:
        theme.fail(f"{engine.LABEL} could not {action} {model}")
    theme.good(f"{engine.LABEL}: {model} {action}ed")


async def _shelf(engine: type[BaseInferenceEngine]) -> Shelf:
    """What ``engine``'s library has; exits saying why where it has none."""
    try:
        library.of(engine)
    except LibraryError as exc:
        theme.fail(str(exc))
    if (shelf := await library.read(engine)) is None:
        theme.fail(library.not_running(engine))
    return shelf


def _offered(offers: list[Offer], shelf: Shelf) -> None:
    for offer in offers:
        size = format_bytes(offer.size) if offer.size else "size unknown"
        have = shelf.has(offer.model)
        note = "on this machine" if have else shelf.short_of(offer)
        dates = [
            f"{label} {format_date(at)}"
            for label, at in (("released", offer.released), ("updated", offer.updated))
            if at
        ]
        said = ", ".join(filter(None, (size, offer.about, *dates, note)))
        typer.echo(f"  {offer.model}: {said}")


@app.command()
async def models() -> None:
    """The models on the text engine's machine, and those it suggests."""
    engine = inference_engine_class()
    shelf = await _shelf(engine)
    theme.good(f"{engine.LABEL}: {format_bytes(shelf.free)} free")
    for m in shelf.held:
        serving = " (serving)" if m.model == shelf.serving else ""
        typer.echo(f"  {m.model}: {format_bytes(m.size)}{serving}")
    if shelf.fetching:
        said = hearing_server.progress(shelf.fetching)
        typer.echo(f"  {shelf.fetching.model}: downloading, {said}")
    if shelf.suggested:
        typer.echo("Suggested:")
        _offered(shelf.suggested, shelf)


@app.command()
async def search(
    query: Annotated[str, typer.Argument(help="A model's name, or part of it.")],
) -> None:
    """Search Hugging Face for models the text engine reads."""
    engine = inference_engine_class()
    shelf = await _shelf(engine)
    try:
        found = await library.search(engine, query)
    except LibraryError as exc:
        theme.fail(str(exc))
    if not found:
        theme.warn("No models match")
    _offered(found, shelf)


async def _ask(action: Action, model: str) -> Shelf:
    """Ask it of the library, and hand back what that held before."""
    engine = inference_engine_class()
    before = await _shelf(engine)
    try:
        await library.ask(engine, action, model)
    except LibraryError as exc:
        theme.fail(str(exc))
    return before


WATCH_SECONDS = 1.0  # between looks at a download
GONE_LOOKS = 3  # with nothing downloading: it was cancelled
START_LOOKS = 30  # before it is said to have started
Wanted = Annotated[str, typer.Argument(help="owner/repo, as search shows it.")]


@app.command()
async def download(model: Wanted) -> None:
    """Download a model; the one serving keeps serving. Stopping this
    leaves it downloading (``inference cancel``)."""
    engine = inference_engine_class()
    before = await _ask("fetch", model)
    last, quiet = "", 0
    while quiet < (GONE_LOOKS if last else START_LOOKS):
        await asyncio.sleep(WATCH_SECONDS)
        shelf = await _shelf(engine)
        failed = shelf.failed if shelf.failed != before.failed else None
        if failed and (failed.model, failed.action) == (model, "fetch"):
            theme.fail(failed.why)
        if shelf.has(model):
            use = f"llm use {model}"
            if not restart.switchable(engine):
                use = f"{engine.MODEL_SETTING}={model} in .env"
            theme.good(f"{model} is on this machine: {use}")
            return
        said = hearing_server.progress(shelf.fetching) if shelf.fetching else ""
        quiet = 0 if said else quiet + 1
        if said and said != last:
            typer.echo(said)
            last = said
    theme.fail(f"{model} was cancelled")


@app.command()
async def cancel(model: Wanted) -> None:
    """Stop a model's download."""
    await _ask("cancel", model)
    theme.good(f"Cancelling {model}")


@app.command()
async def remove(model: Wanted) -> None:
    """Delete a model from the machine; never the one serving."""
    await _ask("remove", model)
    theme.good(f"Removing {model}")


def _url(server: ModuleType = speech_server) -> str:
    """Where the speech server (or ``hearing_server``) is; exits saying how
    to set one where none is."""
    if url := server.reach(settings):
        return url
    theme.fail(server.UNSET)


@app.command()
async def speech() -> None:
    """What the speech server reports, and its voices by accent and gender."""
    reading = await speech_server.read(_url())
    if not reading.available:
        theme.fail(f"{speech_server.unanswered(reading.base_url)} ({reading.error})")
    theme.good(f"{speech_server.NAME} at {reading.base_url}")
    found = speech_server.figures(reading) + speech_server.facts(reading)
    for label, value in found:
        typer.echo(f"  {label}: {value}")
    for group, names in speech_server.grouped(reading.voices):
        typer.echo(f"  {group}: {', '.join(names)}")
    if hint := speech_server.left_off(reading.closed):
        theme.warn(hint)


@app.command()
async def speak(
    text: Annotated[str, typer.Argument(help="The line to say.")],
    voice: Annotated[
        str, typer.Option("--voice", "-v", help="One of the server's voices.")
    ] = speech_server.VOICE,
    out: Annotated[
        Path, typer.Option("--out", "-o", help="Where the MP3 goes.")
    ] = Path("speech.mp3"),
) -> None:
    """Say a line in one of the speech server's voices, into an MP3."""
    try:
        audio = await speech_server.say(_url(), text, voice)
    except speech_server.SpeechServerError as exc:
        theme.fail(str(exc))
    await asyncio.to_thread(out.write_bytes, audio)
    theme.good(f"Said in {voice}: {out}")


@app.command("speech-model")
async def speech_model(
    action: Annotated[str, typer.Argument(help="unload or reload")],
) -> None:
    """Unload the speech server's model, or load it again."""
    try:
        await speech_server.move(_url(), action)
    except (ValueError, speech_server.SpeechServerError) as exc:
        theme.fail(str(exc))
    theme.good(f"{speech_server.NAME}: {action}ed")


@app.command()
async def hearing() -> None:
    """The hearing server's models, and those in memory where it says."""
    reading = await hearing_server.read(_url(hearing_server))
    if doing := reading.busy:
        theme.fail(f"{hearing_server.NAME} {doing}")
    if not reading.available:
        theme.fail(f"{hearing_server.unanswered(reading.base_url)} ({reading.error})")
    theme.good(f"{hearing_server.NAME} at {reading.base_url}")
    for label, value in hearing_server.figures(reading):
        typer.echo(f"  {label}: {value}")
    for model in reading.models:
        typer.echo(f"  {model}{' (in memory)' if reading.in_memory(model) else ''}")


@app.command("hearing-model")
async def hearing_model(
    action: Annotated[str, typer.Argument(help="load or unload")],
    model: Annotated[str, typer.Argument(help="One of the server's models.")],
) -> None:
    """Load one of the hearing server's models into memory, or unload it."""
    try:
        await hearing_server.move(_url(hearing_server), action, model)
    except (ValueError, speech_server.SpeechServerError) as exc:
        theme.fail(str(exc))
    theme.good(f"{hearing_server.NAME}: {model} {action}ed")


def _become(argv: list[str], install: str) -> None:
    """This process becomes the server ``argv`` starts (Ctrl-C stops it),
    said first; where it is not installed, how to get it."""
    theme.good(" ".join(argv))
    try:
        os.execvp(argv[0], argv)
    except FileNotFoundError:
        theme.fail(f"{argv[0]} is not installed: {install}")


def _folders() -> tuple[Path, Path]:
    """Ollama's folder, and the one a llama-server router serves."""
    return (
        Path(settings.OLLAMA_MODELS).expanduser(),
        Path(settings.LLAMACPP_MODELS_DIR).expanduser(),
    )


async def _link(ollama: Path, folder: Path) -> None:
    linked = await asyncio.to_thread(link, folder, ollama)
    theme.good(f"Linked {len(linked)} of Ollama's models into {folder}")
    for name in linked:
        typer.echo(f"  {name}")


@app.command("link-ollama")
async def link_ollama() -> None:
    """Link Ollama's GGUF models into llama-server's --models-dir
    (LLAMACPP_MODELS_DIR)."""
    ollama, folder = _folders()
    if not pulled_here(ollama):
        theme.fail(f"No Ollama models at {ollama} (OLLAMA_MODELS)")
    await _link(ollama, folder)
    typer.echo("Serve the folder: make llama")


@app.command()
async def llama() -> None:
    """Serve llama.cpp's models on this machine (make llama): Ollama's
    linked in when it is here, then this process becomes a llama-server
    router over LLAMACPP_MODELS_DIR, on LLAMACPP_BASE_URL's port, at
    LLAMACPP_CONTEXT, with LLAMACPP_ARGS; each model with an MTP head drafts
    LLAMACPP_MTP_DRAFTS tokens ahead. Ctrl-C stops it."""
    ollama, folder = _folders()
    if pulled_here(ollama):
        await _link(ollama, folder)
    folder.mkdir(parents=True, exist_ok=True)
    preset = None
    drafts = settings.LLAMACPP_MTP_DRAFTS
    if drafts and (text := await asyncio.to_thread(mtp_preset, folder, drafts)):
        path = folder / ".mtp.ini"
        await asyncio.to_thread(path.write_text, text)
        preset = str(path)
    argv = router_command(
        str(folder),
        LlamaCppEngine.port(),
        settings.LLAMACPP_CONTEXT,
        settings.LLAMACPP_ARGS,
        preset,
    )
    _become(argv, "brew install llama.cpp")


@app.command()
async def splash() -> None:
    """Serve Splash on this machine (make splash) on SPLASH_BASE_URL's port,
    where the app's containers reach it, with SPLASH_ARGS: on the model
    selected for it (``llm use``, the API, Overseer), else SPLASH_MODEL,
    downloaded at its first start. It stays up, starting Splash again on
    the selection when it changes (``inference.restart``); Ctrl-C stops
    both. A model the installed Splash is too old for is refused first,
    before its weights download."""
    if shutil.which("splash") is None:
        theme.fail(f"splash is not installed: brew install {TAP}")

    def command(model: str) -> list[str]:
        return serve_command(model, SplashEngine.port(), settings.SPLASH_ARGS)

    try:
        await restart.follow(SplashEngine, command)
    except restart.CannotServeError as refused:
        theme.fail(str(refused))


@app.command("llama-unload")
async def llama_unload() -> None:
    """Free every model llama.cpp holds in memory (the Overseer's Unload,
    for all of them); the next turn loads its own again."""
    engine = LlamaCppEngine()
    status = await engine.get_server_status()
    if not status.available:
        theme.fail(f"No llama.cpp at {engine.base_url} (make llama)")
    if not status.running_models:
        theme.good("Nothing loaded")
        return
    for model in status.running_models:
        if not await engine.move("unload", model.name):
            theme.fail(f"Could not unload {model.name}")
        theme.good(f"Unloaded {model.name}")


def _kokoro_start() -> list[str]:
    """Kokoro-FastAPI's start script for this machine, on its GPU where it
    has one: a Mac's, or an NVIDIA card's (``nvidia-smi`` on the PATH).
    Windows' scripts serve on 8880 whatever PORT says."""
    gpu = "gpu" if shutil.which("nvidia-smi") else "cpu"
    if platform.system() == "Windows":
        return ["powershell", "-ExecutionPolicy", "Bypass", "-File", f"start-{gpu}.ps1"]
    if platform.system() == "Darwin":
        gpu = "gpu_mac"
    return ["bash", f"start-{gpu}.sh"]


@app.command()
async def kokoro() -> None:
    """Serve Kokoro-FastAPI on this machine (make kokoro): its start script
    in SPEECH_SERVER_DIR (on its GPU where it has one), on SPEECH_BASE_URL's
    port, with the two flags that open its model and process to the
    Overseer. Ctrl-C stops it."""
    folder = Path(settings.SPEECH_SERVER_DIR).expanduser()
    argv = _kokoro_start()
    if not (folder / argv[-1]).is_file():
        theme.fail(
            f"No {speech_server.NAME} at {folder} (SPEECH_SERVER_DIR): "
            f"git clone https://github.com/remsky/Kokoro-FastAPI {folder}"
        )
    port = urlsplit(speech_server.reach(settings) or "").port or 8880
    # Its script runs uv itself: this project's venv would take its installs.
    env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
    env |= {speech_server.DEV: "true", speech_server.DEBUG: "true", "PORT": str(port)}
    theme.good(f"{folder / argv[-1]} on port {port}")
    os.chdir(folder)
    os.execvpe(argv[0], argv, env)


# mlx-audio's server, taking a clone's clip inline (the script says why).
MLX_AUDIO_HOST = Path(__file__).parents[2] / "scripts" / "mlx_audio_host.py"
# Pinned, as uvx otherwise fetches the newest at each start: 0.6.12 began
# refusing a clip's line that named a voice, and a call went silent.
MLX_AUDIO_PACKAGE = "mlx-audio[server]==0.6.12"


@app.command("mlx-audio")
async def mlx_audio() -> None:
    """Serve mlx-audio on this machine (make mlx-audio): this process
    becomes its server on MLX_AUDIO_BASE_URL's port, run by ``uvx`` on the
    Python its wheels are built for; it loads Qwen3-TTS (downloaded at the
    first line) when a line is first asked of it. Apple silicon only.
    Ctrl-C stops it."""
    if not MLX_AUDIO_HOST.is_file():
        theme.fail(
            f"No {MLX_AUDIO_HOST.name}: it comes with the AI service's ai[voice]"
        )
    url = mlx_audio_server.reach(settings) or ""
    port = urlsplit(url).port or mlx_audio_server.PORT
    argv = ["uvx", "--python", "3.12", "--from", MLX_AUDIO_PACKAGE, "python"]
    _become([*argv, str(MLX_AUDIO_HOST), "--port", str(port)], "brew install uv")
