"""The rules a service is held to by the parts pattern (``service_parts``),
each read from its ``Folder``: why it matters, what shows it is broken and
what to do about it."""

from collections.abc import Callable
from typing import TYPE_CHECKING

from app.services.system.file_budget import DECLARATION_LINES, LOGIC_LINES
from app.services.system.patterns import Rule

if TYPE_CHECKING:
    from app.services.system.service_parts import Folder


def has(label: str) -> Callable[["Folder"], bool]:
    """Whether a folder has the part ``label``."""
    return lambda f: f.has[label]


def _not_held(f: "Folder") -> bool:
    return not f.held


RULES = (
    Rule(
        "reads-in-queries",
        "Reads live in queries",
        "Reads belong to a package's queries module; domain modules own "
        "writes and orchestration. A read's .exec( anywhere else is one the "
        "next N+1 audit cannot find.",
        lambda f: not f.reads,
        enforced=True,
        evidence=lambda f: f.reads,
        action="Move each read into the package's queries module.",
    ),
    Rule(
        "jobs-wired",
        "Every job is wired",
        "A job function no JOBS list and no caller reaches never runs: "
        "built, tested, and silently not scheduled.",
        lambda f: not f.unwired,
        enforced=True,
        evidence=lambda f: f.unwired,
        action="Add it to JOBS, or delete it.",
    ),
    Rule(
        "router-no-db",
        "Routers leave the database to the service",
        "A router that queries takes the read out of reach of the service's "
        "other callers (jobs, tasks, the CLI) and of the queries module.",
        lambda f: not f.router_db,
        evidence=lambda f: f.router_db,
        action="Move the query into the service and call it from the router.",
    ),
    Rule(
        "has-health",
        "Has a health check",
        "Overseer and the health endpoint only see what checks in: a "
        "service with no health check fails without a word.",
        has("Health"),
        exempt=_not_held,
        enforced=True,
        action="Add a health.py and register its check.",
    ),
    Rule(
        "has-tests",
        "Has tests",
        "No test imports it: a change to it is checked by nothing.",
        has("Tests"),
        exempt=_not_held,
        action="Add a test that imports and exercises it.",
    ),
    Rule(
        "domains",
        "Logic lives in domains",
        "The standard names a service's top-level files; any other module "
        "is a subsystem, and goes in a package under domains/, where every "
        "service keeps them and the next reader looks.",
        lambda f: not f.loose,
        exempt=_not_held,
        evidence=lambda f: f.loose,
        action=(
            "Move it into a package under domains/, named for what it owns, "
            "or under adapters/ if it is something the service talks to."
        ),
    ),
    Rule(
        "size",
        "Files stay readable",
        f"A file is what an agent loads whole: past {LOGIC_LINES} lines "
        f"({DECLARATION_LINES} for models, schemas and other lists) it pages "
        "instead, and one file holding most of its package is a god module "
        "wearing a folder.",
        lambda f: not f.oversized,
        evidence=lambda f: f.oversized,
        action="Move some of its classes or functions into new files beside it.",
    ),
    Rule(
        "through-facade",
        "Other services through their facade",
        "A service that imports another's domains, adapters, queries or "
        "models depends on how that one is organised, not on what it "
        "offers: a refactor inside it breaks a service it never knew of.",
        lambda f: not f.reaching,
        enforced=True,
        evidence=lambda f: f.reaching,
        action=(
            "Call what you need through the other service's service.py, "
            "adding it there if it is missing."
        ),
    ),
    Rule(
        "own-facade",
        "Its own ways in through its facade",
        "A way in (its router, a tool, a job, the CLI, a page) that imports "
        "its own service's domains, queries or models skips service.py: "
        "what the service offers becomes however it is organised inside, "
        "and the map draws the line red.",
        lambda f: not f.skipping,
        exempt=_not_held,
        enforced=True,
        evidence=lambda f: f.skipping,
        action="Import it from the service's service.py, adding it there if missing.",
    ),
    Rule(
        "api-parity",
        "The API offers what a page uses",
        "A page may call a service directly, but a frontend that replaced "
        "it would have only the API: what no route offers, it could not do.",
        lambda f: not f.unoffered,
        evidence=lambda f: f.unoffered,
        action="Give it an API route, unless one already offers the same another way.",
    ),
    Rule(
        "facade",
        "Has a service.py facade",
        "Callers import one module (service.py, or a service/ package) "
        "rather than reaching into its internals.",
        has("Facade"),
        exempt=_not_held,
        action="Add a service.py that the routers and jobs call.",
    ),
)
