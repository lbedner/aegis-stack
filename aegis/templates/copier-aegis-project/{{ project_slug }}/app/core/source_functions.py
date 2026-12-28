"""What a module's functions say, read from its syntax tree for
``source_index``: each one's parameters as written, the names it calls and
how much it does; and what the module imports. The Service pattern reads its
rule from these."""

import ast
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from importlib.util import resolve_name

# A name's identity: its module (dotted), and the member it names there;
# None names the module itself.
Symbol = tuple[str, str | None]


@dataclass(frozen=True)
class Param:
    """A function's parameter: its annotation and default as written."""

    name: str
    annotation: str | None
    default: str | None


@dataclass(frozen=True)
class Function:
    """A function at a module's top level or in a class (``Store.count``)."""

    qualname: str
    start: int  # its first decorator's line, or its own
    end: int
    is_async: bool
    params: tuple[Param, ...]
    calls: frozenset[str]  # each name called in it: ``f()`` and ``x.f()`` call ``f``
    statements: int  # in its body, a docstring not counted
    # The calls made without ``await``, as written: ``f``, ``x.f``.
    unawaited: frozenset[str] = frozenset()
    returns: str | None = None  # its return annotation, as written
    # The calls awaited in a loop (a comprehension's too), as written, at
    # their lines: work done one item after another.
    looped: frozenset[tuple[str, int]] = frozenset()
    # Each call with each class named in what it is given:
    # ``select(User.id)`` is ``("select", "User")``.
    given: frozenset[tuple[str, str]] = frozenset()
    # Its decorators, by the name each calls: ``@a.b(x)`` is ``b``.
    decorators: frozenset[str] = frozenset()


def _written(lines: tuple[str, ...], node: ast.expr | None) -> str | None:
    """``node`` as the source spells it: a slice of ``lines``, by the byte
    offsets ``ast`` gives, rather than an unparse."""
    if node is None:
        return None
    first, last = node.lineno - 1, (node.end_lineno or node.lineno) - 1
    text = "\n".join(lines[first : last + 1]).encode()
    end = len(text) - len(lines[last].encode()) + (node.end_col_offset or 0)
    return text[node.col_offset : end].decode(errors="replace")


def parameters(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
) -> list[tuple[ast.arg, ast.expr | None]]:
    """A function's parameters, each with its default."""
    args = node.args
    positional = args.posonlyargs + args.args
    defaults: list[ast.expr | None] = [None] * (len(positional) - len(args.defaults))
    return list(
        zip(
            positional + args.kwonlyargs,
            [*defaults, *args.defaults, *args.kw_defaults],
            strict=True,
        )
    )


def _params(
    node: ast.FunctionDef | ast.AsyncFunctionDef, lines: tuple[str, ...]
) -> tuple[Param, ...]:
    return tuple(
        Param(arg.arg, _written(lines, arg.annotation), _written(lines, default))
        for arg, default in parameters(node)
    )


def called(func: ast.expr) -> str | None:
    """The name a call is made by: ``f()`` and ``x.f()`` are ``f``."""
    if isinstance(func, ast.Name):
        return func.id
    return func.attr if isinstance(func, ast.Attribute) else None


def passed(call: ast.Call) -> list[ast.expr]:
    """Everything a call is given, by place or by name."""
    return [*call.args, *(k.value for k in call.keywords)]


def arguments(call: ast.Call, positional: tuple[str, ...]) -> dict[str, ast.expr]:
    """A call's arguments by name, its first ones by ``positional``."""
    given = dict(zip(positional, call.args, strict=False))
    return given | {k.arg: k.value for k in call.keywords if k.arg}


def assigned(where: ast.Module | ast.ClassDef | None, name: str) -> ast.expr | None:
    """What a module or class assigns ``name`` at its top; None of neither."""
    for node in where.body if where else ():
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign):
            targets, value = [node.target], node.value
        else:
            continue
        if any(isinstance(t, ast.Name) and t.id == name for t in targets):
            return value
    return None


def spelled(func: ast.expr) -> str | None:
    """A call's name as written, its module or object with it where it is
    a plain name: ``f()`` is ``f``, ``x.f()`` is ``x.f``."""
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        return f"{func.value.id}.{func.attr}"
    return called(func)


def _awaited(value: ast.expr) -> list[ast.Call]:
    """The calls an ``await`` waits on: its call, or either way of a
    conditional (``await (a() if x else b())``)."""
    if isinstance(value, ast.IfExp):
        return [*_awaited(value.body), *_awaited(value.orelse)]
    return [value] if isinstance(value, ast.Call) else []


LOOPS = (
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.ListComp,
    ast.SetComp,
    ast.DictComp,
    ast.GeneratorExp,
)


def _each_pass(loop: ast.AST) -> list[ast.AST]:
    """What a loop runs once an item: its body (a ``while``'s test too), a
    comprehension's element and conditions; never what it iterates over,
    which runs once."""
    if isinstance(loop, ast.For | ast.AsyncFor):
        return [*loop.body]
    if isinstance(loop, ast.While):
        return [loop.test, *loop.body]
    parts: list[ast.AST] = [
        getattr(loop, name) for name in ("elt", "key", "value") if hasattr(loop, name)
    ]
    return parts + [c for g in getattr(loop, "generators", []) for c in g.ifs]


def _written_out(loop: ast.AST) -> bool:
    """A loop over constants written in the code (``("anon", "authed")``):
    a fixed handful, never many items."""
    iters = (
        [loop.iter]
        if isinstance(loop, ast.For | ast.AsyncFor)
        else [g.iter for g in getattr(loop, "generators", [])]
    )
    return bool(iters) and all(
        isinstance(it, ast.Tuple | ast.List | ast.Set)
        and all(isinstance(e, ast.Constant) for e in it.elts)
        for it in iters
    )


def _looped(node: ast.AST) -> frozenset[tuple[str, int]]:
    """The calls ``node`` awaits inside a loop, as written, at their lines;
    not in a loop over a written-out handful (``_written_out``)."""
    found = set()
    loops = (n for n in ast.walk(node) if isinstance(n, LOOPS) and not _written_out(n))
    for loop in loops:
        for inner in (i for part in _each_pass(loop) for i in ast.walk(part)):
            if isinstance(inner, ast.Await):
                for call in _awaited(inner.value):
                    if name := spelled(call.func):
                        found.add((name, call.lineno))
    return frozenset(found)


# The calls that read the table they are given; ``LIVE``, the ones that leave
# out its deleted rows and other owners' (``app/services/shared/queries.py``).
LIVE = frozenset({"live", "live_filters", "live_row"})
READS = LIVE | {
    "select",
    "select_from",
    "join",
    "outerjoin",
    "aliased",
    "get",
    "get_one",
}


def _given(node: ast.AST, calls: list[ast.Call]) -> frozenset[tuple[str, str]]:
    """Each of ``calls``, all in ``node``, with each class (a name in
    capitals) in its arguments, or named by an alias there (``n =
    aliased(Note)``). A join is given what it joins, not its condition, and
    an outer one (``isouter`` too) no alias: the class may be read beside it."""
    aliases = {
        target.id: made.args[0].id
        for made, targets in (
            (n.value, n.targets) for n in ast.walk(node) if isinstance(n, ast.Assign)
        )
        if isinstance(made, ast.Call) and called(made.func) == "aliased"
        if made.args and isinstance(made.args[0], ast.Name)
        for target in targets
        if isinstance(target, ast.Name)
    }
    found = set()
    for call in calls:
        name, given = called(call.func), passed(call)
        if name in ("join", "outerjoin"):
            given = call.args[:1]
            if any(k.arg == "isouter" for k in call.keywords):
                name = "outerjoin"
        for n in (n for g in given for n in ast.walk(g) if isinstance(n, ast.Name)):
            named = n.id if name == "outerjoin" else aliases.get(n.id, n.id)
            if name and named.lstrip("_")[:1].isupper():
                found.add((name, named))
    return frozenset(found)


def span(node: ast.stmt) -> tuple[int, int]:
    """The lines ``node`` takes, from its first decorator to its last line."""
    decorators = getattr(node, "decorator_list", [])
    start = min([d.lineno for d in decorators] + [node.lineno])
    return start, node.end_lineno or node.lineno


def statements(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.stmt]:
    """What ``node``'s body does, its docstring (or a bare ``...``) aside."""
    first = node.body[0]
    said = isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
    return node.body[1:] if said else node.body


def _function(
    node: ast.FunctionDef | ast.AsyncFunctionDef, qualname: str, lines: tuple[str, ...]
) -> Function:
    made: list[ast.Call] = []
    awaited: set[int] = set()
    for n in ast.walk(node):
        if isinstance(n, ast.Call):
            made.append(n)
        elif isinstance(n, ast.Await):
            awaited.update(id(call) for call in _awaited(n.value))
    decorating = {id(n) for d in node.decorator_list for n in ast.walk(d)}
    calls = {name for call in made if (name := called(call.func))}
    unawaited = {
        name
        for call in made
        if id(call) not in awaited and (name := spelled(call.func))
    }
    return Function(
        qualname,
        *span(node),
        isinstance(node, ast.AsyncFunctionDef),
        _params(node, lines),
        frozenset(calls),
        len(statements(node)),
        frozenset(unawaited),
        _written(lines, node.returns),
        _looped(node),
        # What a decorator is given is no read: ``response_model=Note``.
        _given(node, [c for c in made if id(c) not in decorating]),
        frozenset(
            name
            for decorator in node.decorator_list
            if (
                name := called(
                    decorator.func if isinstance(decorator, ast.Call) else decorator
                )
            )
        ),
    )


def functions(
    node: ast.AST, lines: tuple[str, ...], prefix: str = ""
) -> Iterator[Function]:
    """The functions at ``node``'s top level and in its classes, nested."""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.ClassDef):
            yield from functions(child, lines, f"{prefix}{child.name}.")
        elif isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
            yield _function(child, prefix + child.name, lines)


def imported(
    nodes: Iterable[ast.AST], package: str
) -> tuple[dict[str, Symbol], frozenset[str]]:
    """What the imports in ``nodes`` (a tree, walked) of a module in
    ``package`` name: each local name's symbol, and every module read from
    with each name taken from one (``source_index.Module.imports``)."""
    names: dict[str, Symbol] = {}
    imports: set[str] = set()
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                local = alias.asname or alias.name.split(".")[0]
                names[local] = (alias.name if alias.asname else local, None)
                imports.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            module = target_of(node, package)
            imports.add(module)
            for alias in node.names:
                names[alias.asname or alias.name] = (module, alias.name)
                if alias.name != "*":
                    imports.add(f"{module}.{alias.name}")
    return names, frozenset(imports - {""})


def target_of(node: ast.ImportFrom, package: str) -> str:
    """The module an ``from ... import`` reads from, relative ones resolved
    against the importing file's ``package``."""
    if not node.level:
        return node.module or ""
    try:
        return resolve_name("." * node.level + (node.module or ""), package)
    except ImportError:
        return ""  # above the project's top package


def registered_tools(tree: ast.AST) -> frozenset[str]:
    """The functions a module registers as an agent's tools:
    ``register_tool("name", func)``, or ``func=func``."""
    found = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or called(node.func) != "register_tool":
            continue
        func = arguments(node, ("name", "func")).get("func")
        if isinstance(func, ast.Name):
            found.add(func.id)
    return frozenset(found)
