"""Each file's icon, as VS Code's Material Icon Theme draws it, by the
theme's own map of file names and extensions (``static/vendor/file-icons``,
vendored by the framework's ``scripts/vendor_file_icons.py``), read once:
nothing here lists file types."""

from functools import cache
import json
from pathlib import PurePosixPath
from typing import Any, NamedTuple

from .assets import STATIC_DIR

FOLDER = "vendor/file-icons"


class FileIcon(NamedTuple):
    kind: str  # the theme's name for it: python, docker, file
    url: str  # served as is: not fingerprinted, so no manifest to ask
    light_url: str | None = None


@cache
def _theme() -> dict[str, Any]:
    return json.loads((STATIC_DIR / FOLDER / "icons.json").read_text())


def _match(
    theme: dict[str, Any], name: str, extensions: tuple[str, ...]
) -> tuple[str, str | None]:
    light = theme.get("light", {})
    if kind := theme["fileNames"].get(name):
        return str(kind), light.get("fileNames", {}).get(name)
    file_extensions = theme["fileExtensions"]
    for ext in extensions:
        if kind := file_extensions.get(ext):
            return str(kind), light.get("fileExtensions", {}).get(ext)
    return str(theme["file"]), light.get("file")


def icon_for(path: str) -> FileIcon:
    """The icon for ``path``: by its whole name (``Dockerfile``,
    ``pyproject.toml``), then its longest extension the theme knows
    (``d.ts`` before ``ts``), else the theme's plain file."""
    theme = _theme()
    name = PurePosixPath(path).name.lower()
    parts = name.split(".")[1:]
    extensions = tuple(".".join(parts[n:]) for n in range(len(parts)))
    kind, light_kind = _match(theme, name, extensions)
    light_url = f"/static/{FOLDER}/{light_kind}.svg" if light_kind else None
    return FileIcon(kind, f"/static/{FOLDER}/{kind}.svg", light_url)
