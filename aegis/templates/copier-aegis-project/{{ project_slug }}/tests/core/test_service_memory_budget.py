"""What each service costs in memory to load, held to a budget.

A service's dependencies (a provider SDK, a PDF library, an embedding model
pulling in torch) add to every process that loads it, and a review cannot
see that. Each installed service's whole package is imported in a fresh
interpreter on top of what every process loads anyway (config, logging),
and the memory it adds is held to the budget below: over it fails, naming
the service and by how much.

The budget is a ratchet. It records what each service costs today, with
room for noise between machines; raise a service's entry in the same
change that adds the weight, on purpose, and lower it when a change makes
the service lighter.
"""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from functools import cache
from pathlib import Path

import pytest

import app.services
from app.services.system import load_cost
from tests._conformance import CONFORMANCE

# One worker measures every service once (``_costs`` is cached per process).
pytestmark = [CONFORMANCE, pytest.mark.xdist_group("memory_budget")]

# Megabytes each service this project ships adds when all of its modules
# are loaded.
BUDGET_MB = {
    "ai": 135,
    "auth": 55,
    "blog": 40,
    "change_queue": 50,
    "comms": 25,
    "documents": 50,
    "finance": 135,
    "insights": 45,
    "load_test": 20,
    "mail": 45,
    "meetings": 110,
    "ops": 15,
    "payment": 55,
    "rag": 65,
    "research": 55,
    "scheduler": 30,
    "shared": 50,
    # ponytail: fastmcp counts here where the MCP component is installed
    # (78 MB on mcp_finance, 58 without); a per-stack budget if it matters.
    # 100: the aggregate tool's return type is every part's figures, read
    # at import (``aggregate_reads``), so their models count here too (99 MB
    # on mcp_finance, finance's 20 with it).
    "system": 100,
    "tracker": 45,
}
# Allowed over budget before it fails: the larger of these. Memory varies a
# few megabytes by platform and Python version.
TOLERANCE_MB = 15
TOLERANCE_SHARE = 0.25


def _installed() -> list[str]:
    """Each service package in this stack that holds any code."""
    root = Path(app.services.__file__).parent
    return sorted(
        d.name
        for d in root.iterdir()
        if (d / "__init__.py").exists()
        and any(p.stat().st_size for p in d.rglob("*.py") if p.name != "__init__.py")
    )


def _measure(service: str) -> float:
    """What ``service`` adds, in MB, loaded alone in a fresh Python on top
    of the app's core, by Overseer's load-cost probe (``load_cost._load``).
    Alone, not after the parts it uses (Overseer's reading): that bills a
    shared library to whichever part loads first, which varies by stack."""
    try:
        read = asyncio.run(load_cost._load(f"app.services.{service}", []))
    except load_cost.LoadError as exc:
        pytest.fail(f"{service} does not import: {exc}")
    return (read.after - read.before) / 2**20


@cache
def _costs() -> dict[str, float]:
    """Every installed service's cost, measured side by side."""
    services = _installed()
    with ThreadPoolExecutor(max_workers=8) as pool:
        return dict(zip(services, pool.map(_measure, services), strict=True))


def test_the_measure_sees_what_a_service_adds() -> None:
    """All zeros means the measure is broken; one service can be ~free
    (``change_queue`` in the base stack)."""
    assert max(_costs().values()) > 0


@pytest.mark.parametrize("service", _installed())
def test_a_service_stays_within_its_memory_budget(service: str) -> None:
    cost = _costs()[service]
    if service not in BUDGET_MB:
        # A plugin's service: its own package keeps its own budget.
        pytest.skip(f"{service} has no budget here ({cost:.0f} MB today)")
    budget = BUDGET_MB[service]
    limit = budget + max(TOLERANCE_MB, budget * TOLERANCE_SHARE)
    assert cost <= limit, (
        f"{service} adds {cost:.0f} MB when loaded, over its {budget} MB budget"
        f" (limit {limit:.0f} MB): find what grew, or raise the budget on purpose"
    )
