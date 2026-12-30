"""The parts pattern: each service checked against the service standard
(``docs/services/index.md``): which of its conventional parts it has and
which rules it breaks, with the ``path:line`` that shows it.

One instance per services folder that is a part of the system model (a
service, a sub-service with a folder of its own like RAG, the app's shared
code), named by its node. Read from the source index, never imported.
Optional parts (a router, jobs) are inventory, counted on the strip; only
the rules are findings."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any

from app.core import source_index
from app.core.concurrency import once
from app.core.ontology import Kind, current
from app.core.ontology.model import node_id, parse_node_id
from app.core.ontology.parts import node_of, service_folders
from app.core.source_index import Index, Module, within
from app.services.system import api_reach, facade_reach, pattern_findings, patterns
from app.services.system.exec_calls import exec_lines
from app.services.system.facade_reach import DOMAINS, Import
from app.services.system.file_budget import cap_of, dominant, size_note
from app.services.system.part_rules import RULES, has
from app.services.system.patterns import (
    API_PACKAGE,
    SERVICE_PACKAGE,
    Pattern,
    Report,
    SourceText,
    Step,
)

LOADERS = frozenset({"seed", "seeds", "demo_seed", "fixtures"})
LOADERS_WHY = "One-shot loaders, not runtime code: their reads need no queries module."
# A service that keeps its tables elsewhere by decision, with why.
MODELS_ELSEWHERE = {
    "auth": "Auth's tables are core (app/models): other services share them."
}
DATABASE = ("sqlmodel", "sqlalchemy")
# A service's top-level files as the standard names them, each the piece it
# is opened up (``service_pieces``): its title, and its lane, the way a call
# goes (in, wiring, the facade, its data; health a probe beside; constants,
# schemas and a settings mixin, declarations imported from every lane, on
# the rail above them all). The package its subsystems live in makes a
# piece of each too; any other top-level module is a subsystem left loose.
ROUTER = "Router"
PIECES = {
    "service": ("Facade", "facade"),
    "models": ("Models", "data"),
    "queries": ("Queries", "data"),
    "jobs": ("Jobs", "entry"),
    "scheduled_jobs": ("Jobs", "entry"),
    "aggregates": ("Aggregates", "entry"),
    "health": ("Health", "probe"),
    "schemas": ("Schemas", "rail"),
    "deps": ("Deps", "wiring"),
    "constants": ("Constants", "rail"),
    "settings": ("Settings", "rail"),
    "utils": ("Utils", "wiring"),
    "tools": ("Tools", "entry"),
    "change_types": ("Change types", "entry"),
    "mail_hooks": ("Mail hooks", "entry"),  # what it does as mail is filed
    "user_hooks": ("User hooks", "entry"),  # what it says as a user is deleted
    "event_hooks": ("Event hooks", "entry"),  # what it does as a webhook comes
    "sources": ("Sources", "entry"),  # research sources a plugin registers
    "overseer": ("Overseer", "entry"),  # its own page (app.core.overseer_pages)
    # What it talks to (providers, formats): logic, kept in its own package.
    "adapters": ("Adapters", "domains"),
}


def is_health(word: str) -> bool:
    return word == "health" or word.startswith("health_")


def piece_of(word: str) -> tuple[str, str] | None:
    """The standard piece a top-level ``word`` names, its title and lane;
    None for anything else (a domain package, a loader, a loose module)."""
    return PIECES.get("health" if is_health(word) else word)


def _modules(index: Index, package: str) -> list[Module]:
    return [
        module
        for name in sorted(index.paths)
        if within(name, package) and (module := index.get(name)) is not None
    ]


def _execs(index: Index, module: Module, *, writes: bool = True) -> list[int]:
    """The lines ``module`` runs a query on: each ``.exec(`` call, its
    writes left out unless ``writes`` (parsed only where its text has one)."""
    if not any(".exec(" in line for line in module.lines):
        return []
    tree = index.tree(module.name)
    return exec_lines(tree, writes=writes) if tree is not None else []


def place_note(check: str, path: str, line: int, index: Index) -> str:
    """What one place a rule points at says: a file's size, for the size
    rule (its first line is no answer), else the line itself."""
    if check == f"{PARTS.key}.size":
        return size_note(path, index)
    return pattern_findings.text_at(index, path, line)


def _wired(index: Index, module: str, name: str) -> bool:
    """Whether code outside the tests reaches ``module``'s ``name``."""
    symbol = (module, name)
    start = source_index.definition(index, symbol)
    places = source_index.references(index, symbol, tests=False)
    return any(place != start for place in places)


@dataclass(eq=False)
class Folder:
    """A services folder as the pattern reads it, each answer worked out
    once a report."""

    subject: str  # its node in the system model: ``service:blog``
    name: str  # its folder in app/services
    held: bool  # a service of its own: held to the service rules
    index: Index
    routers: list[Module]  # its HTTP surface, in the API package
    tested: bool  # a test imports it
    services: dict[str, str | None]  # each folder's service; None: shared

    @property
    def service(self) -> str | None:
        return self.services.get(self.name)

    @property
    def package(self) -> str:
        return f"{SERVICE_PACKAGE}.{self.name}"

    def words(self, module: Module) -> list[str]:
        """A module's names below the folder: ``domains.chat.queries``."""
        return module.name.removeprefix(self.package).strip(".").split(".")

    @cached_property
    def modules(self) -> list[Module]:
        return _modules(self.index, self.package)

    @cached_property
    def named(self) -> frozenset[str]:
        """Every name its modules go by, at any depth."""
        return frozenset(w for m in self.modules for w in self.words(m))

    @cached_property
    def top(self) -> frozenset[str]:
        """The names at its top level: where the standard's files sit."""
        return frozenset(self.words(m)[0] for m in self.modules)

    @cached_property
    def has(self) -> dict[str, bool]:
        return {label: found(self) for label, (_, found) in HAS.items()}

    @cached_property
    def reads(self) -> list[str]:
        """Each ``.exec(`` of a read outside a queries module (a loader's
        aside): a ``delete``, ``update`` or ``insert`` is a write."""
        return [
            f"{m.path}:{n}"
            for m in self.modules
            if not {"queries", *LOADERS} & set(self.words(m))
            for n in _execs(self.index, m, writes=False)
        ]

    @cached_property
    def router_db(self) -> list[str]:
        """Each line a router queries on: ``.exec(``, or the ``select`` it
        imports from the database's library."""
        found = []
        for module in self.routers:
            imported, _ = module.imported.get("select", ("", None))
            uses = module.uses.get(("select",), ())
            selects = uses if imported.startswith(DATABASE) else ()
            lines = {*selects, *_execs(self.index, module)}
            found += [f"{module.path}:{n}" for n in sorted(lines)]
        return found

    @cached_property
    def loose(self) -> list[str]:
        """Each top-level module or package the standard does not name (a
        loader's aside): a subsystem, which lives under domains/."""
        return [
            f"{m.path}:1"
            for m in self.modules
            if len(words := self.words(m)) == 1
            and words[0] not in {"", DOMAINS, *LOADERS}
            and piece_of(words[0]) is None
        ]

    @cached_property
    def oversized(self) -> list[str]:
        """Each file past the size budget: over its cap, or most of its
        package."""
        over = {m.path for m in self.modules if len(m.lines) > cap_of(m.path)}
        found = over | set(dominant(self.modules))
        return [f"{path}:1" for path in sorted(found)]

    @cached_property
    def reaching(self) -> list[str]:
        return facade_reach.reaching(
            [*self.modules, *self.routers], self.services, self.service
        )

    @cached_property
    def skips(self) -> list[Import]:
        """Its own ways in importing its internals (``facade_reach.skips``):
        its router and each piece in the entry lane (a tool, a job), then
        app code outside the services."""
        entry = [
            m
            for m in self.modules
            if (piece := piece_of(self.words(m)[0])) and piece[1] == "entry"
        ]
        return facade_reach.skips(
            self.index, self.package, self.service, [*self.routers, *entry]
        )

    @cached_property
    def skipping(self) -> list[str]:
        return facade_reach.lines(self.skips)

    @cached_property
    def unoffered(self) -> list[str]:
        return api_reach.unoffered(self.index, self.modules)

    @cached_property
    def unwired(self) -> list[str]:
        """Each job (``*_job``) in a ``jobs`` module nothing runs."""
        return [
            f"{m.path}:{function.start}"
            for m in self.modules
            if self.words(m)[-1] == "jobs"
            for function in m.functions
            if "." not in function.qualname
            and function.qualname.endswith("_job")
            and not _wired(self.index, m.name, function.qualname)
        ]


HAS: dict[str, tuple[str, Callable[[Folder], bool]]] = {
    ROUTER: ("api/<name>: its HTTP surface", lambda f: bool(f.routers)),
    "Facade": ("service.py: what callers import", lambda f: "service" in f.top),
    "Models": (
        "models: its tables",
        lambda f: f.name in MODELS_ELSEWHERE or "models" in f.named,
    ),
    "Queries": (
        "queries: every read (none needed with nothing read)",
        lambda f: "queries" in f.named or not f.reads,
    ),
    "Jobs": (
        "jobs: scheduled work",
        lambda f: not f.named.isdisjoint({"jobs", "scheduled_jobs"}),
    ),
    "Health": (
        "health: its check",
        lambda f: any(is_health(w) for w in f.top),
    ),
    "Tests": ("a test that imports it", lambda f: f.tested),
}

# The parts every service is expected to have (Queries once it reads, by
# its check): a missing one is a gap, its instance's ``missed``. The rest
# are inventory: a service with no scheduled work lacks no jobs.
EXPECTED = frozenset({"Facade", "Queries", "Health", "Tests"})


def _tested(index: Index) -> set[str]:
    """What the project's tests import, their helpers' imports too."""
    return {
        name
        for path in index.paths.values()
        if path.startswith("tests/")
        for name in source_index.imports_of(index.root, path)
    }


def _imported(tested: Iterable[str], package: str) -> bool:
    return any(within(name, package) for name in tested)


def _service_of(subject: str) -> str | None:
    """The service a folder's node is part of: ``service:ai.rag`` is the
    AI service's; shared code is none."""
    kind, name = parse_node_id(subject)
    return name.partition(".")[0] if kind is Kind.SERVICE else None


def folders(source: Any = None) -> list[tuple[str, Folder]]:
    """Each services folder that is a part of the system model. ``source``
    may be another project's root (tests): each folder there a service,
    its router the API package of its name."""
    if isinstance(source, Path):
        index = source_index.at(source)
        tested = _tested(index)
        names = index.packages_in(SERVICE_PACKAGE)
        found = [
            Folder(
                node_id(Kind.SERVICE, name),
                name,
                True,
                index,
                _modules(index, f"{API_PACKAGE}.{name}"),
                _imported(tested, f"{SERVICE_PACKAGE}.{name}"),
                {other: other for other in names},
            )
            for name in names
        ]
        return [(f.subject, f) for f in found]
    index = source_index.project()
    nodes = {n.id: n for n in current().nodes}
    tested = _tested(index)
    api = [
        (m, node_of(m.name, index, set(nodes))) for m in _modules(index, API_PACKAGE)
    ]
    named = service_folders(index, set(nodes))
    services = {name: _service_of(subject) for name, subject in named}
    found = [
        Folder(
            subject,
            name,
            nodes[subject].kind is Kind.SERVICE and nodes[subject].owner is None,
            index,
            [m for m, owner in api if owner == subject],
            _imported(tested, f"{SERVICE_PACKAGE}.{name}"),
            services,
        )
        for name, subject in named
    ]
    return [(f.subject, f) for f in found]


@once
def report() -> Report:
    """This project's parts report, built once a process (Overseer's page
    and map share it): the code changes only by a reload, a new process."""
    return patterns.report(PARTS)


def _layout(f: Folder) -> SourceText:
    """Its modules, as the canonical example shows them: copy the layout."""
    paths = [m.path for m in [*f.modules, *f.routers]]
    return SourceText("\n".join(paths), f.index.paths[f.package])


PARTS = Pattern(
    key="parts",
    title="Service parts",
    summary=(
        "Each service against the service standard: the parts it has (a "
        "router, a service.py facade, models, queries, jobs, a health check, "
        "tests) and the rules it breaks. Optional parts are counted, not failed."
    ),
    steps=tuple(
        Step(
            label,
            detail,
            applies=lambda f: f.held,
            follows=has(label),
            expected=label in EXPECTED,
        )
        for label, (detail, _) in HAS.items()
    ),
    rules=RULES,
    discover=folders,
    function=_layout,
    rank=lambda f: (sum(f.has.values()), f.name),
    subject=lambda f: f.subject,
    exemptions=(
        ("Seeds and fixtures", LOADERS_WHY),
        *((f"{name}'s models", why) for name, why in MODELS_ELSEWHERE.items()),
    ),
)
