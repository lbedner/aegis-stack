"""``deploy drill-check``: a restore drill's checks, from the terminal."""

import json
from pathlib import Path
from typing import Annotated

import typer

from app.components.deploy import drill


async def drill_check(
    restored: Annotated[Path, typer.Argument(help="What restic restored.")],
) -> None:
    """A restore drill's checks on what restic ``restored``, laid out where
    the settings point, as JSON on the last line, each passed or not (aegis
    deploy-restore-drill runs this, and judges them; it exits non-zero
    only when it could not check)."""
    drill.read_alone()
    typer.echo(json.dumps(await drill.drill_check(restored)))
