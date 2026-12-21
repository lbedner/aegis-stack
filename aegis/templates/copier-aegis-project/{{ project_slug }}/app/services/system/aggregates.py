"""What the twin holds of each outside system, as figures
(``app.core.aggregates``): one call for what a walk of its nodes would
count."""

from collections import Counter
from typing import Any

from pydantic import BaseModel
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.database import outside as kept_outside
from app.core.aggregates import Aggregate
from app.core.figures import FIGURES
from app.core.ontology.model import (
    CRON_IS,
    FunctionNode,
    TableNode,
    app_calls,
    counts_as,
    listed_under,
)


class SystemFigures(BaseModel):
    """One outside system, as last read: each field the count its name
    says, by its own labels (a function under each category it is listed
    under, ``listed_under``; its auth ``unset`` where its registry names
    none). ``functions_by_auth[type][auth]``; ``calls_by_app[app]`` is how
    many functions that app uses."""

    model_config = FIGURES

    by_kind: dict[str, int]
    tables_by_schema: dict[str, int]
    views: int
    functions_by_auth: dict[str, dict[str, int]]
    retired: dict[str, int]
    crons_by_type: dict[str, int]
    crons_by_schedule: dict[str, int]
    calls_by_app: dict[str, int]
    uncalled: dict[str, int]


class OutsideFigures(BaseModel):
    """Each outside system the app reads, by its name:
    ``systems["<name>"]`` is that one's own figures."""

    model_config = FIGURES

    systems: dict[str, SystemFigures]


async def outside_systems(session: AsyncSession, days: int | None) -> OutsideFigures:
    found: dict[str, dict[str, Any]] = {}
    for name, (nodes, edges) in (await kept_outside.kept(session)).items():
        calls = app_calls(edges)
        called = {target for _, target in calls}
        tables = [n for n in nodes if isinstance(n, TableNode)]
        functions = [n for n in nodes if isinstance(n, FunctionNode)]
        by_auth: dict[str, Counter[str]] = {}
        for f in functions:
            for under in listed_under(f):
                by_auth.setdefault(under, Counter())[f.auth or "unset"] += 1
        crons = [f for f in functions if f.cron]
        found[name] = {
            "by_kind": Counter(k for n in nodes for k in counts_as(n)),
            "tables_by_schema": Counter(t.name.split(".")[0] for t in tables),
            "views": sum(t.view for t in tables),
            "functions_by_auth": by_auth,
            "retired": Counter(
                under for f in functions if not f.active for under in listed_under(f)
            ),
            "crons_by_type": Counter(f.type for f in crons),
            "crons_by_schedule": Counter(f.schedule or "unset" for f in crons),
            "calls_by_app": Counter(app for app, _ in calls),
            "uncalled": Counter(
                under
                for f in functions
                if f.id not in called
                for under in listed_under(f)
            ),
        }
    return OutsideFigures.model_validate({"systems": found})


AGGREGATES = (
    Aggregate(
        "outside",
        "Each outside system as last read, by its name under `systems`: how"
        " many it holds of each thing, and who uses what (functions_by_auth:"
        f" each function type's, by auth; {CRON_IS})",
        outside_systems,
        dated=False,
    ),
)
