"""The worker task pattern, detected from the queues' registries.

Every engine's registry answers ``queue_tasks(queue)``; each engine wraps
the function it runs differently (TaskIQ's ``original_func``, Dramatiq's
``fn``, arq's ``coroutine``), and ``unwrap`` reaches it. The pattern
itself is engine-free: arguments that cross the broker as JSON, a thin
task handing the work to a service, and a JSON result.
"""

from dataclasses import dataclass
from functools import cache
import inspect
import types
import typing
from typing import Any

from app.core import source_index
from app.core.source_functions import Function
from app.services.system.dry_path import entry_of, hops, reaches_service
from app.services.system.dry_walk import ENQUEUES, HANDS_OFF, HopKind
from app.services.system.patterns import (
    THIN_STATEMENTS,
    Pattern,
    Rule,
    Step,
    returns,
    statement_count,
    thin,
)
from app.services.system.service_patterns import SESSION_NAMES

JSON_TYPES = (str, int, float, bool, type(None), dict, list)
# What a loop over many items may await for each: queueing it (claimed, so
# once), on any engine, never doing it. The session's own bookkeeping
# (``db.flush()``) is the query check's to judge, not this rule's.
FAN_OUT = ENQUEUES | HANDS_OFF | {"claim", "enqueue_once"}
# A cached copy dropped after the refresh that changed it, by the cache
# itself or by a wrapper of the module's own that awaits nothing else.
BUSTS = frozenset({"invalidate", "invalidate_prefix"})
SESSION_OPS = frozenset(
    {"commit", "flush", "rollback", "refresh", "exec", "execute", "get", "delete"}
)


def _busts(owner: str, name: str, module: source_index.Module) -> bool:
    if name in BUSTS:
        return "cache" in owner.lower()
    wrapper = next((f for f in module.functions if f.qualname == name), None)
    if owner or wrapper is None:
        return False
    awaited = wrapper.calls - {c.rpartition(".")[2] for c in wrapper.unawaited}
    return bool(awaited) and awaited <= BUSTS


def _queues_or_books(spelled: str, module: source_index.Module) -> bool:
    """A call awaited in a loop that is not an item's work: queueing it, the
    session keeping its books, or a cached copy dropped (``BUSTS``)."""
    owner, _, name = spelled.rpartition(".")
    return (
        name in FAN_OUT
        or (owner in SESSION_NAMES and name in SESSION_OPS)
        or _busts(owner, name, module)
    )


@dataclass(frozen=True)
class Task:
    queue: str
    name: str
    func: Any


def unwrap(task: Any) -> Any:
    """The function an engine's task object runs."""
    for attr in ("original_func", "fn", "coroutine"):
        func = getattr(task, attr, None)
        if callable(func):
            return func
    return task


def tasks(_source: Any = None) -> list[tuple[str, Task]]:
    """Every task every queue registers, as ``queue.name``."""
    from app.components.worker import registry

    return [
        (f"{queue}.{name}", Task(queue, name, unwrap(task)))
        for queue in registry.discover_worker_queues()
        for name, task in registry.queue_tasks(queue).items()
    ]


def _json(annotation: object, inside: bool = False) -> bool:
    """A type that crosses a broker or a result backend as plain JSON.
    ``Any`` passes only inside a container: ``dict[str, Any]`` is the
    usual JSON object, a bare ``Any`` says nothing."""
    if annotation in JSON_TYPES or (inside and annotation is typing.Any):
        return True
    # A str or int enum serializes as its value.
    if isinstance(annotation, type) and issubclass(annotation, str | int | float):
        return True
    origin = typing.get_origin(annotation)
    if origin in (list, dict, tuple):
        return all(
            _json(a, True) for a in typing.get_args(annotation) if a is not Ellipsis
        )
    if origin in (typing.Union, types.UnionType):
        return all(_json(a, inside) for a in typing.get_args(annotation))
    return False


def _json_args(task: Task) -> bool:
    try:
        hints = typing.get_type_hints(task.func)
    except (NameError, TypeError):
        return False
    params = inspect.signature(task.func).parameters.values()
    # ``*args: T`` and ``**kwargs: T`` cross as a list or dict of T.
    variadic = (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)
    return all(
        p.name in hints and _json(hints[p.name], inside=p.kind in variadic)
        for p in params
    )


def _json_result(task: Task) -> bool:
    return _json(returns(task.func))


def _uses_service(task: Task) -> bool:
    """Its dry path reaches a service."""
    return reaches_service(entry_of(task.func, task.name))


def _function_at(
    index: source_index.Index, symbol: str
) -> tuple[source_index.Module, Function] | None:
    """The function ``symbol`` names (``app.x.f``, ``app.x.C.f``) with its
    module, where the index has it."""
    parts = symbol.split(".")
    for cut in (1, 2):
        module = index.get(".".join(parts[:-cut]))
        qualname = ".".join(parts[-cut:])
        for function in module.functions if module else ():
            if function.qualname == qualname:
                return module, function
    return None


@cache
def _serial(task: Task) -> list[str]:
    """Each ``path:line`` where the task, or a function it calls, awaits
    work in a loop: one item after another."""
    entry = entry_of(task.func, task.name)
    if entry is None:
        return []
    walked = hops(entry)
    top = {h.id for h in walked if h.kind == HopKind.HANDLER}
    # ponytail: the task and what it calls, one call deep: where a job's
    # loop has always lived. A loop further down is a service's own (a
    # stack with no worker scoring in the job); follow deeper if one hides.
    reached = {h.symbol for h in walked if h.id in top or h.parent in top}
    index = source_index.project()
    found = (_function_at(index, symbol) for symbol in reached)
    return sorted(
        f"{module.path}:{line}"
        for module, function in filter(None, found)
        for name, line in function.looped
        if not _queues_or_books(name, module)
    )


def _fans_out(task: Task) -> bool:
    return not _serial(task)


def _rank(task: Task) -> tuple[bool, int]:
    """Taking arguments, in the fewest statements."""
    return (bool(inspect.signature(task.func).parameters), -statement_count(task.func))


TASK = Pattern(
    key="task",
    title="Worker task",
    summary=(
        "Work that runs off the request: enqueued by name, carried by the "
        "queue's broker, run by a worker at the queue's configured concurrency. "
        "The task takes plain JSON arguments, hands the work to a service, and "
        "returns a JSON result."
    ),
    steps=(
        Step("Enqueue", "By name, from a route, job or CLI"),
        Step("Broker", "One Redis stream per queue"),
        Step("Worker", "WORKER_QUEUES[queue].concurrency at once"),
        Step(
            "Arguments", "Plain JSON: ids and values, not objects", follows=_json_args
        ),
        Step("Service", "The task only calls it", follows=_uses_service),
        Step(
            "Result",
            "Kept by the result backend and task history",
            follows=_json_result,
        ),
    ),
    rules=(
        Rule(
            "json-args",
            "JSON arguments",
            "Arguments cross the broker as JSON. Pass ids and plain values and "
            "load the rest inside the task, where the data is current; every "
            "argument annotated so the check can tell.",
            _json_args,
        ),
        Rule(
            "thin",
            "Thin task",
            "The task unpacks its arguments and hands them to a service, so the "
            "same work can run from a route or a job: at most "
            f"{THIN_STATEMENTS} statements around a service call, or one statement.",
            lambda t: thin(t.func, _uses_service(t)),
        ),
        Rule(
            "fan-out",
            "A task per item",
            "Work over many items (conversations, owners, connections) is "
            "queued a task each, claimed so once: the queue runs as many at "
            "once as its concurrency, one slow or failing item holds up none "
            "of the rest, and there is no batch to cap. A job that awaits each "
            "item's work in a loop does them one after another.",
            _fans_out,
            gate=True,
            evidence=_serial,
            action="make a scheduled job a sweep (ServiceJob(..., each=), in "
            "app/core/schedule.py: func returns the items, each does one); "
            "anywhere else queue a task per item (enqueue_once, in "
            "app/components/worker/queue_once.py) instead of awaiting each "
            "in the loop",
        ),
        Rule(
            "json-result",
            "JSON result",
            "The result backend and the task history store what a task returns; "
            "a dict of plain values reads back anywhere.",
            _json_result,
        ),
    ),
    discover=tasks,
    function=lambda t: t.func,
    rank=_rank,
)
