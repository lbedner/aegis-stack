"""The session pattern, read from the app's source with ``ast``: a function
that waits on something outside the database (a model, a provider, a page,
an email, a bucket) does so with no transaction open.

An instance is an async function that uses a session and waits; work it
starts as a task is not followed. A query
opens the session's transaction; ``release_lock``, a commit, a rollback, or
the end of the ``async with`` that opened the session ends it. The wait and
the query are often in different functions, so each function is summed up
(``Summary``) and its callers are read with that: the one flagged is the
one whose query is still open, at the line it waits on. A fake in a test
hides none of it, since nothing is run."""

import ast
from dataclasses import dataclass
from enum import IntEnum
from typing import Any, NamedTuple

from app.core.source_functions import Function
from app.core.source_index import Module, Symbol
from app.services.system.patterns import (
    APP,
    AppFunction,
    Pattern,
    Rule,
    Step,
    index_of,
    read_functions,
)
from app.services.system.session_calls import (
    Branch,
    Calls,
    Closes,
    Event,
    Inner,
    Leaves,
    Loop,
    Opens,
    Reader,
    Tried,
    Waits,
)
from app.services.system.session_names import HANDED

ROUNDS = 40  # of reading every function again, as what they call is known


class State(IntEnum):
    """A session's transaction, in the order the worse of two ways goes."""

    CLOSED = 0
    AS_HANDED = 1  # nothing done with it yet: the caller knows
    OPEN = 2


# Each session's state; None for a way that has left the function.
Held = dict[str, State] | None


class Left(NamedTuple):
    """A way out of a loop's body: by ``break``, or ``continue``."""

    broke: bool
    held: Held


@dataclass(frozen=True)
class Summary:
    """A function as its callers need it."""

    waits: bool = False  # it can wait on something outside
    waits_as_handed: bool = False  # ... before ending the transaction handed in
    left: State = State.AS_HANDED  # the session it was handed, after it


@dataclass(frozen=True)
class SessionFunction(AppFunction):
    lines: tuple[int, ...]  # where it waits with a transaction open


def _join(ways: list[Held]) -> Held:
    """What may be so after any of ``ways``."""
    going = [way for way in ways if way is not None]
    if not going:
        return None
    return {
        session: max(way.get(session, State.CLOSED) for way in going)
        for session in {s for way in going for s in way}
    }


class _Run:
    """One function run over what its callees are known to do."""

    def __init__(self, known: dict[Symbol, Summary]) -> None:
        self.known = known
        self.waits = self.as_handed = self.uses = False
        self.lines: set[int] = set()
        self.returned: list[Held] = []
        self.failed: list[Held] = []  # what is held at each wait: it may raise

    def of(self, events: list[Event]) -> Summary:
        after = self._run_whole(events, {HANDED: State.AS_HANDED})
        left = (after or {}).get(HANDED, State.AS_HANDED)
        return Summary(self.waits, self.as_handed, left)

    def _run_whole(self, events: list[Event], held: Held) -> Held:
        """A function's whole body: what is held at its end or a return."""
        outer, self.returned = self.returned, []
        end = self._run(events, held, [])
        after = _join([end, *self.returned])
        self.returned = outer
        return after

    def _wait(self, line: int, held: dict[str, State]) -> None:
        self.waits = True
        self.as_handed |= State.AS_HANDED in held.values()
        if State.OPEN in held.values():
            self.lines.add(line)

    def _run(self, events: list[Event], held: Held, out: list[Left]) -> Held:
        """``held`` after ``events``; ``out`` takes it where a loop is left."""
        for event in events:
            if held is None:
                return None
            match event:
                case Opens(session) | Closes(session):
                    self.uses = True
                    opens = isinstance(event, Opens)
                    held = held | {session: State.OPEN if opens else State.CLOSED}
                case Waits(line):
                    self._wait(line, held)
                    self.failed.append(held)
                case Calls():
                    held = self._call(event, held)
                case Branch(ways):
                    held = _join([self._run(way, held, out) for way in ways])
                case Tried():
                    held = self._try(event, held, out)
                case Loop():
                    held = self._loop(event, held)
                case Inner(body):
                    held = self._run_whole(body, held)
                case Leaves(by):
                    if by is ast.Return:
                        self.returned.append(held)
                    elif by is not ast.Raise:
                        out.append(Left(by is ast.Break, held))
                    return None
        return held

    def _loop(self, loop: Loop, held: Held) -> Held:
        """After a loop: twice round, as a pass may hold what the last left."""
        left: list[Left] = []
        for _ in range(2):
            left = []
            end = self._run(loop.body, held, left)
            held = _join([held, end, *(way.held for way in left if not way.broke)])
        broke = [way.held for way in left if way.broke]
        return _join(broke if loop.endless else [held, *broke])

    def _try(self, tried: Tried, held: Held, out: list[Left]) -> Held:
        """After a ``try``: a handler starts from what was held at a wait,
        the likeliest to raise; ``after`` runs whichever way it is left."""
        returned, self.returned = self.returned, []
        failed, self.failed = self.failed, []
        left: list[Left] = []
        ends = [self._run(tried.body, held, left)]
        if tried.handlers:
            start = _join(self.failed or [held, *ends, *self.returned])
            self.failed = []
            ends += [self._run(way, start, left) for way in tried.handlers]

        def finish(way: Held) -> Held:
            return self._run(tried.after, way, out)

        inside, self.failed = self.failed, failed
        self.failed = failed + [finish(_join(inside))]
        self.returned = returned + [finish(_join(self.returned))]
        out += [Left(way.broke, finish(way.held)) for way in left]
        return finish(_join(ends))

    def _call(self, call: Calls, held: dict[str, State]) -> dict[str, State]:
        reached = [self.known.get(t, Summary()) for t in call.targets]
        self.uses |= bool(call.sessions)
        if any(s.waits for s in reached):
            self.waits = True
            as_handed = any(s.waits_as_handed for s in reached)
            # One it is handed and ends first is not held while it waits.
            during = {
                session: state
                if as_handed or session not in call.sessions
                else State.CLOSED
                for session, state in held.items()
            }
            self._wait(call.line, during)
            self.failed.append(during)
        left = max(s.left for s in reached)
        if left is State.AS_HANDED:
            return held
        return held | dict.fromkeys(call.sessions, left)


def _runs(functions: dict[Symbol, list[Event]]) -> dict[Symbol, _Run]:
    """Each of ``functions`` that does anything, run until what they say of
    each other stops changing."""
    doing = {symbol: events for symbol, events in functions.items() if events}
    known: dict[Symbol, Summary] = {}
    runs: dict[Symbol, _Run] = {}
    for _ in range(ROUNDS):
        runs = {symbol: _Run(known) for symbol in doing}
        found = {symbol: runs[symbol].of(events) for symbol, events in doing.items()}
        if found == known:
            break
        known = found
    return runs


def waiting(source: Any = None) -> list[tuple[str, SessionFunction]]:
    """Every async function that uses a session and waits on something
    outside. ``source`` may be another root (tests); anything else means
    this project's ``app``."""
    runs = _runs(Reader(index_of(source, APP)).functions())

    def read(function: Function, module: Module, path: str) -> SessionFunction | None:
        run = runs.get((module.name, function.qualname))
        if run is None or not (function.is_async and run.waits and run.uses):
            return None
        return SessionFunction.of(
            function, module, path, lines=tuple(sorted(run.lines))
        )

    return read_functions(source, APP, read)


def _released(f: SessionFunction) -> bool:
    return not f.lines


SESSION = Pattern(
    key="session",
    title="Session",
    summary=(
        "A function that reads the database and waits on something outside it: "
        "a model, a provider, an email. No transaction is open while it waits."
    ),
    steps=(
        Step("Read", "What the wait needs, on the session it was handed"),
        Step(
            "Release",
            "await release_lock(session), or a commit",
            follows=_released,
        ),
        Step("Wait", "The model, the provider, the page: seconds, or a timeout"),
        Step("Write", "What came back, in a new transaction"),
    ),
    rules=(
        Rule(
            "release-first",
            "Waits with no transaction open",
            "A query opens a transaction that lasts until a commit. On SQLite "
            "it holds the one write lock (unless opened read_only), so every "
            "other write waits for the "
            "model or provider too, then fails with 'database is locked'; on "
            "Postgres it keeps a connection from the pool.",
            _released,
            gate=True,
            action=(
                "await release_lock(session) (app/core/db.py) between the last "
                "query and the wait. It commits: where what is written so far "
                "must not be kept without the answer, wait first, then write."
            ),
            evidence=lambda f: [f"{f.folder}/{f.path}:{line}" for line in f.lines],
        ),
    ),
    discover=waiting,
    function=lambda f: f.source,
    rank=lambda f: (f.path.startswith("services/"), -f.statements),
)
