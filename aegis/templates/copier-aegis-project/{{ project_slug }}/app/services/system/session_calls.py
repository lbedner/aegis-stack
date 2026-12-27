"""What a function does with its database session and with the world
outside, in the order it runs: the reading behind the session pattern
(``session_patterns``). Each step is a query, a release, a wait on
something outside, or a call into the project's code, with what a branch, a
loop or a session of its own holds kept as such. What the names in it are,
``session_names`` says."""

from __future__ import annotations

import ast
from collections.abc import Iterable, Iterator
from enum import IntEnum
from typing import NamedTuple

from app.core.source_functions import called, passed
from app.core.source_index import Index, Symbol
from app.core.source_members import Def
from app.services.system.dry_walk import ENQUEUES
from app.services.system.session_names import (
    AGENT_CALLS,
    HANDED,
    OUTSIDE,
    Reading,
    SessionNames,
)

# A session's calls that open its transaction, and those that end it.
OPENS = frozenset(
    "begin_nested delete exec execute flush get get_one merge refresh run_sync "
    "scalar scalars stream stream_scalars".split()
)
CLOSES = frozenset({"close", "commit", "rollback"})
RELEASE = "release_lock"  # ``app.core.db``: the same, said by name
# Handed a call or a function to run apart: nobody waits for it here.
APART = ENQUEUES | frozenset(
    "add_task background create_task ensure_future start_soon".split()
)
# What a library's object does without asking anything over the network.
ASKS_NOTHING = frozenset(
    "aclose close construct_event json model_dump raise_for_status".split()
)
# Runs a function on a thread, and those that run the calls they are given.
THREAD = "to_thread"
TOGETHER = frozenset({"gather", "shield", "wait", "wait_for"})


class Waited(IntEnum):
    """Whether a call is waited on."""

    NO = 0
    IF_ASYNC = 1  # made for an awaited call, which awaits what is async
    YES = 2


class Opens(NamedTuple):
    session: str


class Closes(NamedTuple):
    session: str


class Waits(NamedTuple):
    line: int


class Calls(NamedTuple):
    line: int
    targets: tuple[Symbol, ...]  # one, or each kind of the class it is of
    sessions: frozenset[str]  # those it is handed


class Branch(NamedTuple):
    ways: tuple[list[Event], ...]


class Tried(NamedTuple):
    body: list[Event]
    handlers: tuple[list[Event], ...]
    after: list[Event]  # ``finally``: however the rest is left


class Loop(NamedTuple):
    body: list[Event]
    endless: bool = False  # left only by a ``break``, or for good


class Inner(NamedTuple):
    """A function defined in this one, run: its ``return`` ends only it."""

    body: list[Event]


class Leaves(NamedTuple):
    """The end of this way: ``return``, ``raise``, ``break``, ``continue``."""

    by: type[ast.stmt]


Event = Opens | Closes | Waits | Calls | Branch | Tried | Loop | Inner | Leaves


class Reader:
    """Every function of ``index``, read as events."""

    def __init__(self, index: Index) -> None:
        self.names = SessionNames(index)

    def functions(self) -> dict[Symbol, list[Event]]:
        """Every async function, and each plain one they wait on a thread
        for (or on one it calls)."""
        found: dict[Symbol, list[Event]] = {}
        pending = [
            (module.name, function.qualname)
            for module in self.names.modules()
            for function in module.functions
            if function.is_async
        ]
        while pending:
            symbol = pending.pop()
            if symbol not in found:
                found[symbol] = self.read(symbol)
                pending += [t for call in _calls(found[symbol]) for t in call.targets]
        return found

    def read(self, symbol: Symbol) -> list[Event]:
        module, node = (
            self.names.index.get(symbol[0]),
            self.names.source.definition(symbol),
        )
        if module is None or not isinstance(node, Def):
            return []
        return list(self._body(node.body, self.names.reading(symbol, module, node)))

    def _body(self, body: Iterable[ast.stmt], scope: Reading) -> Iterator[Event]:
        for statement in body:
            yield from self._statement(statement, scope)

    def _statement(self, node: ast.stmt, scope: Reading) -> Iterator[Event]:
        def ran(body: Iterable[ast.stmt]) -> list[Event]:
            return list(self._body(body, scope))

        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
                return
            case ast.If():
                yield from self._value(node.test, scope)
                yield Branch((ran(node.body), ran(node.orelse)))
            case ast.Match():
                yield from self._value(node.subject, scope)
                last = node.cases[-1]
                rest = isinstance(last.pattern, ast.MatchAs) and not (
                    last.pattern.pattern or last.guard
                )
                ways = [ran(case.body) for case in node.cases]
                yield Branch((*ways, *([] if rest else [[]])))
            case ast.For() | ast.AsyncFor():
                yield from self._value(node.iter, scope, _by(node))
                yield Loop(ran(node.body))
                yield from ran(node.orelse)
            case ast.While():
                endless = isinstance(node.test, ast.Constant) and bool(node.test.value)
                yield Loop([*self._value(node.test, scope), *ran(node.body)], endless)
            case ast.Try() | ast.TryStar():
                yield Tried(
                    ran([*node.body, *node.orelse]),
                    tuple(ran(handler.body) for handler in node.handlers),
                    ran(node.finalbody),
                )
            case ast.With() | ast.AsyncWith():
                yield from self._with(node, ran(node.body), scope)
            case _:
                for child in ast.iter_child_nodes(node):
                    yield from self._value(child, scope)
                if isinstance(node, ast.Return | ast.Raise | ast.Break | ast.Continue):
                    yield Leaves(type(node))

    def _with(
        self, node: ast.With | ast.AsyncWith, body: list[Event], scope: Reading
    ) -> Iterator[Event]:
        own = None
        for item in node.items:
            made = item.context_expr
            if (name := self.names.opened(item, scope)) is not None:
                own = name
            elif not (isinstance(made, ast.Call) and _asks_nothing(made.func)):
                yield from self._value(made, scope, _by(node))
        if own is None:
            yield from body
        else:
            yield Closes(own)  # new, or not yet begun
            yield Tried(body, (), [Closes(own)])

    def _value(
        self, node: ast.AST, scope: Reading, waited: Waited = Waited.NO
    ) -> Iterator[Event]:
        """What working out ``node`` does, its inner parts first."""
        match node:
            case ast.Lambda():
                return
            case ast.Await():
                yield from self._value(node.value, scope, Waited.YES)
            case ast.Call():
                yield from self._call(
                    node, scope, waited if scope.is_async else Waited.YES
                )
            case ast.IfExp():
                yield from self._value(node.test, scope)
                ways = (node.body, node.orelse)
                yield Branch(tuple(list(self._value(w, scope, waited)) for w in ways))
            case ast.ListComp() | ast.SetComp() | ast.GeneratorExp() | ast.DictComp():
                for made in node.generators:
                    over = Waited.YES if made.is_async else waited
                    yield from self._value(made.iter, scope, over)
                parts = [test for made in node.generators for test in made.ifs]
                if isinstance(node, ast.DictComp):
                    parts += [node.key, node.value]
                else:
                    parts.append(node.elt)
                yield Loop([e for p in parts for e in self._value(p, scope, waited)])
            case _:
                for child in ast.iter_child_nodes(node):
                    yield from self._value(child, scope, waited)

    def _call(self, call: ast.Call, scope: Reading, waited: Waited) -> Iterator[Event]:
        name, func = called(call.func), call.func
        if name in APART:
            return
        given = passed(call)
        inner = waited if name in TOGETHER else min(waited, Waited.IF_ASYNC)
        for expr in given:
            yield from self._value(expr, scope, inner)
        if isinstance(func, ast.Attribute):
            yield from self._value(func.value, scope)
        if waited is Waited.NO:
            return
        if name == THREAD and call.args:
            yield from self._on_thread(call.args[0], call, scope)
        elif name == RELEASE:
            yield Closes(min(self.names.given(call, scope), default=HANDED))
        elif name in AGENT_CALLS or self.names.is_outside(func, scope):
            if waited is Waited.YES and not _asks_nothing(func):
                yield Waits(call.lineno)
        elif (session := self._asked(func, scope)) is not None:
            if waited is Waited.YES:
                yield (Closes if name in CLOSES else Opens)(session)
        else:
            yield from self._reached(func, call, scope, waited)
            for expr in given:  # a function handed on is run there
                if isinstance(expr, ast.Lambda):
                    yield from self._value(expr.body, scope, Waited.YES)
                elif isinstance(expr, ast.Name | ast.Attribute):
                    yield from self._reached(expr, call, scope, waited)

    def _asked(self, func: ast.expr, scope: Reading) -> str | None:
        """The session a call is a query or a commit of, if it is one."""
        if not isinstance(func, ast.Attribute) or func.attr not in OPENS | CLOSES:
            return None
        if self.names.class_of(func.value, scope):  # a service of that method
            return None
        return self.names.session(func.value, scope)

    def _on_thread(
        self, func: ast.expr, call: ast.Call, scope: Reading
    ) -> Iterator[Event]:
        """What a function does on its thread, all of it waited for: a
        library's call, a project one, or one only the caller knows, which
        in a module that has such a library is taken for its."""
        body = func.body if isinstance(func, ast.Lambda) else func
        ran = body.func if isinstance(body, ast.Call) else body
        if self.names.is_outside(ran, scope):
            if not _asks_nothing(ran):
                yield Waits(call.lineno)
        elif found := list(self._reached(ran, call, scope, Waited.YES)):
            yield from found
        elif isinstance(ran, ast.Name) and ran.id in scope.params:
            if any(m.partition(".")[0] in OUTSIDE for m in scope.module.imports):
                yield Waits(call.lineno)

    def _reached(
        self, func: ast.expr, call: ast.Call, scope: Reading, waited: Waited
    ) -> Iterator[Event]:
        """The project code ``func`` runs; one defined in this function is
        read in its place, on the sessions it closes over."""
        if isinstance(func, ast.Name) and func.id in scope.inner:
            inner = scope.inner.pop(func.id)  # once: it may call itself
            yield Inner(list(self._body(inner.body, scope)))
            scope.inner[func.id] = inner
            return
        targets = self.names.targets(func, scope)
        if waited is Waited.IF_ASYNC:
            targets = tuple(t for t in targets if self.names.is_async(t))
        if targets:
            yield Calls(call.lineno, targets, self.names.given(call, scope))


def _calls(events: Iterable[Event]) -> Iterator[Calls]:
    """Each call in ``events``, whatever way it is on."""
    for event in events:
        match event:
            case Calls():
                yield event
            case Branch(ways):
                for way in ways:
                    yield from _calls(way)
            case Tried(body, handlers, after):
                for way in (body, *handlers, after):
                    yield from _calls(way)
            case Loop(body) | Inner(body):
                yield from _calls(body)


def _by(node: ast.stmt) -> Waited:
    """What an ``async for`` or ``async with`` goes through, it waits on."""
    return Waited.YES if isinstance(node, ast.AsyncFor | ast.AsyncWith) else Waited.NO


def _asks_nothing(func: ast.expr) -> bool:
    """A class, which only makes an object, or one of ``ASKS_NOTHING``."""
    name = called(func) or ""
    return name in ASKS_NOTHING or name.lstrip("_")[:1].isupper()
