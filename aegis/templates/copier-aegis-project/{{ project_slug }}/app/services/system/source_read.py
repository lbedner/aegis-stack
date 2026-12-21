"""What ``ontology`` reads of the app's code, an admin's: a route's dry
path (``route``), and a name as its source says it now (``source``), read
through ``source_index`` (nothing is indexed ahead). Only the app's own
modules (``app.*``), so a test, a library, ``.env`` or any file that is not
a module is never read; hidden with Overseer's Code
(``dry_path.require_code_shown``)."""

import ast
import asyncio

from app.core import source_index
from app.core.source_functions import span
from app.core.source_index import Index, within
from app.services.shared.deps import caller_is_admin
from app.services.system import cuts, dry_path
from app.services.system.tool_models import RouteWalk, SourceRead, Walk

MAX_LINES = 150  # one definition, not a turn's worth of file


async def _admins(what: str) -> None:
    if not await caller_is_admin():
        raise ValueError(f"{what} is its code: an admin's to read.")


async def route_walk(route: str, limit: int) -> RouteWalk:
    """``route``'s dry path, its first ``limit`` hops (``total`` has them all)."""
    await _admins("A route's dry path")
    walked = await dry_path.of(route)
    hops = walked.hops[:limit]
    return RouteWalk(
        dry_path=Walk.model_validate({**dict(walked), "hops": hops}),
        total={"hops": len(walked.hops)},
        note=cuts.cut(None, len(walked.hops), limit, cuts.WALKED),
    )


async def of(name: str) -> SourceRead:
    """``name`` (``app.x.y`` or ``app.x.y.Name``) read, for an admin."""
    await _admins("A part's source")
    return await asyncio.to_thread(read, source_index.project(), name)


def read(index: Index, name: str) -> SourceRead:
    """``name`` as a module (what it defines) or a module's top-level name
    (its whole definition, decorators included), while the source is shown."""
    dry_path.require_code_shown()
    module, member = _split(index, name)
    found = index.get(module)
    if found is None or not found.path.startswith("app/"):
        raise ValueError(f"No module {module!r} in the app.")
    if member is None:
        return SourceRead(module=module, path=found.path, names=found.defined)
    statement = _statement(index.tree(module), found.defined.get(member))
    if statement is None:
        known = ", ".join(found.defined)
        raise ValueError(f"{module} defines no {member!r}; it defines: {known}")
    start, end = span(statement)
    cut = end - start + 1 > MAX_LINES
    lines = found.lines[start - 1 : end][:MAX_LINES]
    return SourceRead(
        module=module,
        path=found.path,
        name=member,
        start=start,
        end=end,
        text="\n".join(lines),
        cut=cut or None,
    )


def _split(index: Index, name: str) -> tuple[str, str | None]:
    """The module ``name`` names, and the name in it, if any."""
    module, _, member = name.rpartition(".")
    whole = name if name in index or not module else module
    if not within(whole, "app"):
        raise ValueError(f"{name!r}: only the app's own modules (app.*) read.")
    return (whole, None) if whole == name else (whole, member)


def _statement(tree: ast.Module | None, line: int | None) -> ast.stmt | None:
    """The top-level statement defining the name at ``line``."""
    if tree is None or line is None:
        return None
    return next((s for s in tree.body if s.lineno <= line <= (s.end_lineno or 0)), None)
