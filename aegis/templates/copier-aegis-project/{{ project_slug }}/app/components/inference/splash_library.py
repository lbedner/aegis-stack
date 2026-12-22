"""Splash's models, through the installer it ships beside its launcher
(``libexec/install/models.py``, what its desktop app runs): it downloads a
model with the draft it is served with, without serving it, and removes one
without the files another uses, each told in lines of JSON. No documented
command of Splash's, so all that knows of it is here.
"""

import asyncio
from asyncio.subprocess import DEVNULL, PIPE
from collections.abc import AsyncIterator, Callable
import json
import os
from pathlib import Path
import shutil
from typing import Any

import anyio

from app.components.inference.library import (
    Held,
    LibraryError,
    ModelLibrary,
    Offer,
)
from app.core.concurrency import stop_process
from app.core.log import logger

# How long a cancelled installer has to end before it is killed.
STOP_SECONDS = 5.0


def _shipped() -> Path:
    """The folder Splash's own code is in; ``LibraryError`` where it is not
    installed here, or not as this knows it."""
    launcher = shutil.which("splash")
    home = Path(launcher).resolve().parents[1] / "libexec" if launcher else None
    if home is None or not (home / "install/models.py").is_file():
        raise LibraryError("Splash's model installer is not on this machine")
    return home


async def _python(home: Path, *argv: str, **options: Any) -> asyncio.subprocess.Process:
    """Splash's own Python, started on ``argv``."""
    return await asyncio.create_subprocess_exec(
        *(str(home / "python/bin/python3"), "-s", *argv),
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        stdin=DEVNULL,
        **options,
    )


class SplashLibrary(ModelLibrary):
    # ponytail: MLX only. A GGUF repo holds many builds, and Splash takes
    # one by name (repo:variant); list its files to offer those from a search.
    TAGS = ("mlx",)

    def folder(self) -> Path:
        """The Hub's cache, which its installer downloads into."""
        named = os.environ.get("HF_HUB_CACHE")
        home = os.environ.get("HF_HOME", "~/.cache/huggingface")
        return Path(named or f"{home}/hub").expanduser()

    def _links(self) -> Path:
        """Where Splash links its models, whose files are in ``folder``."""
        named = os.environ.get("SPLASH_DATA_DIR")
        support = named or "~/Library/Application Support/Splash"
        return Path(support).expanduser() / "models"

    async def held(self) -> list[Held]:
        """Each link ``owner/repo[:variant]`` it made, and what the record in
        it says its files are, each file on disk once: one can be both the
        text and the vision weights."""
        found: list[Held] = []
        root = anyio.Path(self._links())
        async for link in root.glob("*/*"):
            if link.parent.name.startswith(".") or not await link.is_symlink():
                continue
            try:
                record = json.loads(await (link / "model.json").read_text())
                sizes = {
                    await (link / name).resolve(): file["bytes"]
                    for name, file in record["files"].items()
                }
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                continue  # half made, or half gone
            model = f"{link.parent.name}/{link.name}"
            found.append(Held(model=model, size=sum(sizes.values())))
        return sorted(found, key=lambda m: m.model)

    async def suggested(self) -> list[Offer]:
        """``suggested-models.tsv``: a model, its name, the smallest memory
        and the download in GB, and a few words."""
        home = await asyncio.to_thread(_shipped)
        listed = anyio.Path(home / "install/suggested-models.tsv")
        rows = [
            line.split("\t")
            for line in (await listed.read_text()).splitlines()
            if line and not line.startswith("#")
        ]
        return [
            Offer(
                model=model,
                name=name,
                memory=int(memory) * 1024**3,
                size=int(size) * 10**9,
                about=about,
            )
            for model, name, memory, size, about in rows
        ]

    async def fetch(self, model: str, said: Callable[[int, int], None]) -> None:
        # The model, its projector and its draft are repositories of their
        # own, one after another: what is said is all of them so far.
        repos: dict[str, tuple[int, int]] = {}
        try:
            async for event in self._run(model, "prepare", "--json-progress"):
                if event.get("event") == "download":
                    repos[event["repo"]] = (event["done"], event["total"])
                    arrived, of = zip(*repos.values(), strict=True)
                    said(sum(arrived), sum(of))
        except asyncio.CancelledError:
            await _sweep()
            raise

    async def remove(self, model: str) -> None:
        async for _ in self._run(model, "remove"):
            pass

    async def _run(self, model: str, *command: str) -> AsyncIterator[dict[str, Any]]:
        """What the installer says as it goes; ``LibraryError`` with why,
        where it fails. Left early, it is stopped."""
        home = await asyncio.to_thread(_shipped)
        installer = str(home / "install/models.py")
        argv = ("-u", installer, "--model", model, *command)
        run = await _python(home, *argv, stdout=PIPE)
        assert run.stdout is not None
        why = "Splash's installer did not say why"
        try:
            async for line in run.stdout:
                if not line.startswith(b"{"):
                    continue  # said to a person
                event = json.loads(line)
                if event.get("event") == "error":
                    why = event["message"]
                yield event
            if await run.wait():
                raise LibraryError(why)
        finally:
            await stop_process(run, STOP_SECONDS)


async def _sweep() -> None:
    """Delete the part-files a stopped download leaves, which none reuses:
    Splash's own cleanup, which leaves a live download's alone."""
    home = await asyncio.to_thread(_shipped)
    clean = "from install import hub; hub.remove_abandoned_downloads()"
    run = await _python(home, "-c", clean, cwd=home)
    if await run.wait():
        logger.warning("Splash did not clean up after a stopped download")
