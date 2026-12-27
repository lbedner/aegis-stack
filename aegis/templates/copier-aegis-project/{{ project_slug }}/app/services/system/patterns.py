"""The backend's patterns, detected from the running app.

A pattern is one definition: the steps of its diagram, how to find its
instances, and its rules, each with the reason behind it and what is
exempt. The Overseer's Patterns page renders a report of it; a test holds
the enforced rules at zero violations; an agent can read the same report
before building. Instances are found, never listed by hand, so the
catalog cannot drift from the code.

Routes are ``route_patterns``'s. A component with a pattern of its own
defines it beside its code (``app.components.worker.patterns``) with the
same pieces and the function helpers below.
"""

import ast
from collections.abc import Callable
from dataclasses import dataclass, field
import inspect
from pathlib import Path
import textwrap
from types import ModuleType
import typing
from typing import Any, ClassVar, NamedTuple, Self, TypeVar

from fastapi.routing import APIRoute
from pydantic import BaseModel

from app.core import source_index
from app.core.concurrency import once
from app.core.discovery import present
from app.core.log import logger
from app.core.source_functions import Function, statements
from app.core.source_index import Module
from app.core.source_tests import Case

API_PACKAGE = "app.components.backend.api"
COMPONENT_PACKAGE = "app.components"
APP = "app"  # the app's folder, from the project's root
SERVICE_PACKAGE = "app.services"
PROJECT_ROOT = source_index.ROOT
# Past this many statements a handler or task is doing work a service
# should own. From the shipped routes: audited admin actions take four or
# five, the token and registration handlers ten or more.
THIN_STATEMENTS = 5
# Reported only where asked for: the routes' takes the app's routes, and
# the tests are no part of the running app, and more source than it.
ASIDE = frozenset({"route", "test"})

Check = Callable[[Any], bool]


def _never(_target: Any) -> bool:
    return False


def _no_rank(_target: Any) -> tuple[Any, ...]:
    return ()


@dataclass(frozen=True)
class Rule:
    key: str
    title: str
    why: str
    check: Check
    exempt: Check = _never
    # Enforced rules are held at zero violations by the test suite; the
    # rest are reported on the page and left to judgement.
    enforced: bool = False
    # A gated rule's known debt stands, but a new place breaking it blocks
    # a change (``patterns check --strict``), as an enforced rule's does.
    gate: bool = False
    # The ``path:line``s that show an instance breaks it (where the
    # instance is, when None), and what to do about it (its title, when "").
    evidence: Callable[[Any], list[str]] | None = None
    action: str = ""
    # Whether this project can be held to it at all.
    asked: Callable[[], bool] = lambda: True

    @property
    def weight(self) -> str:
        """What breaking it does, as said to a reader."""
        if self.enforced:
            return "enforced"
        return "blocks new ones" if self.gate else "advisory"


@dataclass(frozen=True)
class Step:
    label: str
    detail: str
    # The instances this step is relevant to (all when None), and the
    # check that one of them follows it. A step with no ``follows`` is
    # counted but not scored: every protected route has a current user.
    applies: Check | None = None
    follows: Check | None = None
    # An optional step (a router, jobs) is inventory: counted, never missed.
    expected: bool = True


@dataclass(frozen=True)
class Pattern:
    key: str
    title: str
    summary: str
    steps: tuple[Step, ...]
    rules: tuple[Rule, ...]
    # source -> (label, target) for every instance; the page hands in the
    # app's routes, which a pattern that finds its own instances ignores.
    discover: Callable[[Any], list[tuple[str, Any]]]
    # The function to read for an instance's source.
    function: Callable[[Any], Any]
    # Orders clean instances; the highest is the canonical example.
    rank: Callable[[Any], tuple[Any, ...]] = field(default=_no_rank)
    # The system model's node an instance's findings are about (its
    # function's owner, when None).
    subject: Callable[[Any], str] | None = None
    # What is exempt by decision, with why: shown beside the rules.
    exemptions: tuple[tuple[str, str], ...] = ()

    @property
    def asked(self) -> tuple[Rule, ...]:
        """The rules this project is held to."""
        return tuple(rule for rule in self.rules if rule.asked())

    def check(self, rule: str) -> str:
        """``rule`` as its findings name it."""
        return f"{self.key}.{rule}"


class SourceText(NamedTuple):
    """Source already read from disk, for patterns whose instances are not
    importable objects (services are read with ``ast``)."""

    text: str
    path: str
    line: int = 1

    @classmethod
    def of(cls, function: Function | Case, lines: tuple[str, ...], path: str) -> Self:
        """``function``'s own lines of its module's ``lines``, at ``path``."""
        text = "\n".join(lines[function.start - 1 : function.end])
        return cls(text, path, function.start)


@dataclass(frozen=True)
class AppFunction:
    """A function of the app's as a pattern reads it from the source."""

    folder: ClassVar[str] = APP
    path: str  # under ``folder``
    qualname: str
    statements: int
    source: SourceText

    @classmethod
    def of(cls, function: Function, module: Module, path: str, **own: Any) -> Self:
        """``function`` of ``module``, with what the pattern says of it."""
        text = SourceText.of(function, module.lines, f"{cls.folder}/{path}")
        return cls(path, function.qualname, function.statements, text, **own)

    @property
    def group(self) -> str:
        """The part of the app it is in: ``services/system``."""
        return "/".join(self.path.split("/")[:2])


Read = TypeVar("Read")


def index_of(source: Any, folder: str) -> source_index.Index:
    """The files a pattern reads: ``source``'s, when it is a ``Path``
    (another root: tests), else this project's under ``folder``."""
    if isinstance(source, Path):
        return source_index.at(source)
    return source_index.at(PROJECT_ROOT, folder)


def read_functions(
    source: Any, folder: str, read: Callable[[Function, Module, str], Read | None]
) -> list[tuple[str, Read]]:
    """What ``read`` makes of each function under ``folder`` (from the
    project's root; ``source``, when a ``Path``, is another root: tests),
    each labelled ``path: qualname`` by its path under ``folder``. Read
    with ``ast``, never imported: no import side effects."""
    index = index_of(source, folder)
    prefix = "" if isinstance(source, Path) else f"{folder}/"
    found = []
    for name, path in sorted(index.paths.items(), key=lambda item: item[1]):
        module = index.get(name)
        if module is None:
            logger.warning("A pattern skipped an unreadable module", path=path)
            continue
        relative = path.removeprefix(prefix)
        for function in module.functions:
            if (made := read(function, module, relative)) is not None:
                found.append((f"{relative}: {function.qualname}", made))
    return found


class Instance(NamedTuple):
    label: str
    target: Any
    findings: list[str]  # the rules it breaks, by key
    missed: list[str]  # the steps that apply to it it does not follow


class RuleReport(NamedTuple):
    key: str
    title: str
    why: str
    weight: str  # ``Rule.weight``
    applicable: int
    violations: list[Instance]

    @property
    def followed(self) -> int:
        return self.applicable - len(self.violations)


class StepReport(NamedTuple):
    label: str
    detail: str
    applicable: int
    followed: int | None


class Report(NamedTuple):
    pattern: Pattern
    instances: list[Instance]
    rules: list[RuleReport]
    steps: list[StepReport]
    canonical: Instance | None

    @property
    def enforced(self) -> list[RuleReport]:
        return [rule for rule in self.rules if rule.weight == "enforced"]


# Function helpers, shared by every pattern ---------------------------------


def returns(call: Any) -> object:
    """A callable's return annotation, resolved; None if unreadable."""
    try:
        return typing.get_type_hints(call).get("return")
    except (NameError, TypeError):
        return None


def from_services(obj: object) -> bool:
    """A service module, function or class; not a schema that lives there."""
    if isinstance(obj, ModuleType):
        return obj.__name__.startswith(SERVICE_PACKAGE)
    if isinstance(obj, type) and issubclass(obj, BaseModel):
        return False
    return str(getattr(obj, "__module__", "")).startswith(SERVICE_PACKAGE)


def body(func: Any) -> list[ast.stmt] | None:
    """A function's statements, docstring aside; None if unreadable."""
    try:
        tree = ast.parse(textwrap.dedent(inspect.getsource(func)))
    except (OSError, TypeError, SyntaxError):
        return None
    function = tree.body[0]
    if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
        return None
    return statements(function)


def _logs(statement: ast.stmt) -> bool:
    """A bare ``logger.<level>(...)`` line: not work."""
    call = statement.value if isinstance(statement, ast.Expr) else None
    target = call.func if isinstance(call, ast.Call) else None
    return (
        isinstance(target, ast.Attribute)
        and isinstance(target.value, ast.Name)
        and target.value.id == "logger"
    )


def thin(func: Any, uses_service: bool) -> bool:
    """Hands the work on (a service; for a route, its component's module too)
    in a few statements, or is one statement
    (a constant answer, or a single delegation) with no work to hand over.
    Log lines are not counted."""
    does = body(func)
    if does is None:
        return False
    work = [s for s in does if not _logs(s)]
    return len(work) == 1 or (uses_service and len(work) <= THIN_STATEMENTS)


def statement_count(func: Any) -> int:
    return len(body(func) or [])


def label(route: APIRoute) -> str:
    methods = ",".join(sorted(m for m in route.methods or () if m != "HEAD"))
    return f"{methods} {route.path}"


# Reports --------------------------------------------------------------------


def _missed(steps: tuple[Step, ...], target: Any) -> list[str]:
    return [
        s.label
        for s in steps
        if s.follows
        and s.expected
        and (s.applies is None or s.applies(target))
        and not s.follows(target)
    ]


def report(pattern: Pattern, source: Any = ()) -> Report:
    """Every instance of ``pattern`` found in ``source``, checked against its
    rules and steps. The canonical example is the highest-ranked instance
    that follows every rule and every step: an agent copies the example,
    not the diagram, so the example must be the diagram."""
    asked = pattern.asked
    listed = [
        Instance(
            name,
            target,
            [
                rule.key
                for rule in asked
                if not rule.exempt(target) and not rule.check(target)
            ],
            _missed(pattern.steps, target),
        )
        for name, target in pattern.discover(source)
    ]
    rules = [
        RuleReport(
            rule.key,
            rule.title,
            rule.why,
            rule.weight,
            sum(1 for i in listed if not rule.exempt(i.target)),
            [i for i in listed if rule.key in i.findings],
        )
        for rule in asked
    ]
    steps = []
    for step in pattern.steps:
        relevant = [
            i.target for i in listed if step.applies is None or step.applies(i.target)
        ]
        followed = None if step.follows is None else sum(map(step.follows, relevant))
        steps.append(StepReport(step.label, step.detail, len(relevant), followed))
    clean = [i for i in listed if not i.findings and not i.missed]
    canonical = max(
        clean, key=lambda i: (pattern.rank(i.target), i.label), default=None
    )
    return Report(pattern, listed, rules, steps, canonical)


def source(func: Any) -> tuple[str, str]:
    """A function's source and its file relative to the project."""
    if isinstance(func, SourceText):
        return func.text, func.path
    path = Path(inspect.getsourcefile(func) or "")
    try:
        shown = str(path.resolve().relative_to(PROJECT_ROOT))
    except ValueError:
        shown = path.name
    return inspect.getsource(func), shown


def installed_patterns() -> dict[str, Pattern]:
    """Every pattern this project has: routes, services and their parts,
    async functions and tests always, queries with a table that keeps its
    deleted rows, functions that wait on something outside with a database,
    worker tasks with the worker."""
    from app.services.system.async_patterns import ASYNC
    from app.services.system.query_patterns import QUERY, tables
    from app.services.system.route_patterns import ROUTE
    from app.services.system.service_parts import PARTS
    from app.services.system.service_patterns import SERVICE
    from app.services.system.session_patterns import SESSION
    from app.services.system.testing_patterns import TEST

    found = {p.key: p for p in (ROUTE, SERVICE, PARTS, ASYNC, TEST)}
    if tables():
        found[QUERY.key] = QUERY
    if present("app.core.db"):
        found[SESSION.key] = SESSION
    try:
        from app.components.worker.patterns import TASK
    except ImportError:  # no worker component in this project
        return found
    return found | {"task": TASK}


def checks() -> list[str]:
    """Every rule this project is checked against, named as its findings
    are (``Finding.check``)."""
    return [p.check(r.key) for p in installed_patterns().values() for r in p.asked]


@once
def own_reports() -> dict[str, Report]:
    """Every installed pattern's report, by key, but the ``ASIDE`` ones,
    built once a process: the code changes only by a reload. The map, the
    system tools and the Patterns page share them; the parts report is
    ``service_parts.report``'s."""
    from app.services.system import service_parts

    return {
        key: service_parts.report() if key == service_parts.PARTS.key else report(p)
        for key, p in installed_patterns().items()
        if key not in ASIDE
    }
