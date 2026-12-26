"""The query pattern, read from the app's source with ``ast``: a table that
keeps its deleted rows (``SoftDeletes``) is read through ``live``, or
``live_filters`` for a column or a total of it.

An instance is a function that reads one: selects it, joins to it, aliases
it or gets a row by id. Each table a function reads is one it hands to
``live``. A table only looked up beside what is read (an outer join) is not
read: a filter on it would drop the rows it is beside."""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core import source_index
from app.core.source_functions import LIVE, READS, Function
from app.core.source_index import Module
from app.services.system.async_patterns import resolved
from app.services.system.patterns import (
    APP,
    PROJECT_ROOT,
    AppFunction,
    Pattern,
    Rule,
    Step,
    read_functions,
)

KEEPS_DELETED = "app.core.soft_deletes.SoftDeletes"


@dataclass(frozen=True)
class QueryFunction(AppFunction):
    by_hand: frozenset[str]  # the tables it reads and does not hand to ``live``


def tables(source: Any = None) -> frozenset[str]:
    """The tables that keep their deleted rows, by class, read from the
    ``models`` modules (``app.core.model_registry`` finds them nowhere
    else); ``source`` as ``queries`` takes it."""
    root = isinstance(source, Path)
    index = source_index.at(source) if root else source_index.at(PROJECT_ROOT, APP)
    return frozenset(
        name
        for path in index.paths
        if "models" in path.split(".") and (module := index.get(path))
        for name, bases in module.classes.items()
        if KEEPS_DELETED in {resolved(base, module) for base in bases}
    )


def queries(source: Any = None) -> list[tuple[str, QueryFunction]]:
    """Every function that reads a table with deleted rows in it. ``source``
    may be another root (tests); anything else means this project's
    ``app``."""
    kept = tables(source)

    def read(function: Function, module: Module, path: str) -> QueryFunction | None:
        def given_to(*calls: str) -> set[str]:
            names = {name for call, name in function.given if call in calls}
            return {module.imported.get(n, ("", n))[1] or n for n in names} & kept

        found = given_to(*READS)
        if not found:
            return None
        by_hand = frozenset(found - given_to(*LIVE, "outerjoin"))
        return QueryFunction.of(function, module, path, by_hand=by_hand)

    return read_functions(source, APP, read)


def _through_live(f: QueryFunction) -> bool:
    return not f.by_hand


QUERY = Pattern(
    key="query",
    title="Query",
    summary=(
        "A read of a table that keeps its deleted rows. It starts from live, "
        "which leaves them out and asks whose rows are wanted."
    ),
    steps=(
        Step("Table", "Inherits SoftDeletes: a deleted row stays, marked"),
        Step(
            "Live rows",
            "live(Table, owner_user_id), or select(...) with "
            ".where(*live_filters(Table, owner_user_id))",
            follows=_through_live,
        ),
        Step("The rest", "What this read is for: .where(...), .order_by(...)"),
    ),
    rules=(
        Rule(
            "through-live",
            "Reads through live",
            "A read that spells the owner and deleted checks out forgets one "
            "sooner or later, and shows what was deleted, or someone else's. "
            "live asks for the owner every time (None for everyone's), and "
            "with_deleted=True says the deleted ones are wanted.",
            _through_live,
            gate=True,
            action=(
                "Start from live(Table, owner_user_id), or give "
                "live_filters(Table, owner_user_id) to .where(...) for a "
                "column, a total or a joined table; where rows with no owner "
                "are everyone's, live(Table, None) and visible_to(...) "
                "(app/services/shared/queries.py)."
            ),
        ),
    ),
    discover=queries,
    function=lambda f: f.source,
    rank=lambda f: (f.path.startswith("services/"), -f.statements),
)
