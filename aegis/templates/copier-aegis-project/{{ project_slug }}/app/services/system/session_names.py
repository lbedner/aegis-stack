"""What a name means to the session pattern (``session_calls``): as the dry
path has it (``dry_names``), and also a library's object that asks something
over the network (``OUTSIDE``), which session an expression is or carries,
and every function a call may run where only the caller knows the class.
ponytail: a method of an object whose class nothing says is not followed;
annotate it."""

import ast
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import cached_property
import re

from app.core.source_constants import Constants, UnreadError
from app.core.source_functions import called, parameters, passed
from app.core.source_index import Index, Module, Symbol
from app.core.source_members import Def
from app.services.system.async_patterns import resolved
from app.services.system.dry_names import SELF, Names, Scope, local, unawaited
from app.services.system.service_patterns import OPENERS, SESSION_NAMES

# Libraries that ask something over the network, and the one class of a
# library that does so among many that do not.
OUTSIDE = frozenset(
    "aiohttp anthropic boto3 google googleapiclient groq httpx imaplib openai "
    "plaid requests resend smtplib snaptrade_client stripe twilio".split()
)
OUTSIDE_CLASSES = frozenset({"pydantic_ai.Agent"})
# An agent's own calls, known by name on one held as ``Any``.
AGENT_CALLS = frozenset({"realtime", "run_stream_events"})
HANDED = ""  # the session a function is given, or its object carries
# A parameter that is a database session: not one that opens or lists them,
# nor a chat's or a checkout's.
A_SESSION = re.compile(r"[\"']?([\w]+\.)*(Async)?Session[\"']?( \| None)?")


class _Unchanged(Index):
    """An index whose files stay as they are while it is read: each one's
    time is looked at once, not at every name."""

    def __init__(self, index: Index) -> None:
        self.root, self.paths = index.root, index.paths
        self._got: dict[str, Module | None] = {}

    def get(self, name: str) -> Module | None:
        if name not in self._got:
            self._got[name] = super().get(name)
        return self._got[name]


@dataclass
class Reading(Scope):
    """One function being read."""

    is_async: bool = True  # else every call in it is waited on
    sessions: dict[str, str] = field(default_factory=dict)  # name: which one
    outside: set[str] = field(default_factory=set)  # names of library objects
    called: dict[str, Symbol] = field(default_factory=dict)  # name: a function
    inner: dict[str, Def] = field(default_factory=dict)  # defined in it


class SessionNames(Names):
    """The project's names, as the session pattern reads them."""

    def __init__(self, index: Index) -> None:
        super().__init__(_Unchanged(index))
        self.constants = Constants(self.index)
        self._outside: dict[Symbol, set[str]] = {}
        self._carries: dict[Symbol, bool] = {}
        self._handed_back: dict[Symbol, tuple[Symbol | None, bool]] = {}
        self._kinds: dict[tuple[Symbol, str], tuple[Symbol, ...]] = {}

    def modules(self) -> Iterator[Module]:
        for name in self.index.paths:
            if module := self.index.get(name):
                yield module

    # What the names in a function are ---------------------------------------

    def reading(self, function: Symbol, module: Module, node: Def) -> Reading:
        """``function``, its names said, ready to be read."""
        scope = Reading(module, 0, is_async=isinstance(node, ast.AsyncFunctionDef))
        self.enter(scope, function, node)
        for arg, default in parameters(node):
            if self._says_outside(scope.module, arg.annotation):
                scope.outside.add(arg.arg)
            said = ast.unparse(arg.annotation) if arg.annotation else ""
            if A_SESSION.fullmatch(said) and arg.arg not in scope.outside:
                scope.sessions[arg.arg] = HANDED
            if isinstance(default, ast.Name):
                self._bind_function(arg.arg, default, scope)
        self._locals(node, scope)
        return scope

    def _locals(self, node: Def, scope: Reading) -> None:
        for inner in ast.walk(node):
            if isinstance(inner, Def) and inner is not node:
                scope.inner[inner.name] = inner
            elif isinstance(inner, ast.Assign) and len(inner.targets) == 1:
                self._bind(inner.targets[0], inner.value, scope)
            elif isinstance(inner, ast.NamedExpr):
                self._bind(inner.target, inner.value, scope)
            elif isinstance(inner, ast.AnnAssign) and isinstance(
                inner.target, ast.Name
            ):
                if inner.value:
                    self._bind(inner.target, inner.value, scope)
                self._say(inner.target.id, inner.annotation, scope)
            elif isinstance(inner, ast.With | ast.AsyncWith):
                for item in inner.items:
                    if item.optional_vars is None:
                        continue
                    self._bind(item.optional_vars, item.context_expr, scope)
                    if name := self.opened(item, scope):
                        scope.sessions[name] = name

    def _say(self, name: str, annotation: ast.expr, scope: Reading) -> None:
        """What a local is by its annotation."""
        if typed := self.source.typed(scope.module.name, annotation):
            scope.types[name] = typed
        if self._says_outside(scope.module, annotation):
            scope.outside.add(name)

    def _bind(self, target: ast.expr, value: ast.expr, scope: Reading) -> None:
        """What a local is: a library's object, a project one (and the
        session it carries), a function, or something the reader cannot say."""
        if isinstance(target, ast.Tuple) and self.is_outside(value, scope):
            scope.outside |= {e.id for e in target.elts if isinstance(e, ast.Name)}
        if not isinstance(target, ast.Name):
            return
        name = target.id
        if self.is_outside(value, scope):
            scope.outside.add(name)
        elif made := self.made(value, scope):
            scope.types[name] = made
            call = unawaited(value)
            if isinstance(call, ast.Call) and (given := self.given(call, scope)):
                scope.sessions[name] = min(given)
        elif not self._bind_function(name, value, scope):
            scope.params.setdefault(name, False)

    def _bind_function(self, name: str, value: ast.expr, scope: Reading) -> bool:
        """``ask = about``, or ``ask = optional(MODULE, "about")``."""
        found = self.resolve(value, scope)
        if isinstance(value, ast.Call) and called(value.func) == "optional":
            try:
                said = [self.constants.value(scope.module.name, a) for a in value.args]
            except UnreadError:
                said = []
            found = (said[0], said[1]) if len(said) == 2 else None
        if not self.is_function(found) or found is None:
            return False
        scope.called[name] = found
        return True

    def _says_outside(self, module: Module, annotation: ast.expr | None) -> bool:
        return any(
            _outside(resolved(ast.unparse(node), module))
            for node in (ast.walk(annotation) if annotation else ())
            if isinstance(node, ast.Name | ast.Attribute)
        )

    def is_outside(self, expr: ast.expr, scope: Reading) -> bool:
        """A library's object, or what one of its calls hands back."""
        if isinstance(expr, ast.Await | ast.Subscript):
            return self.is_outside(expr.value, scope)
        if isinstance(expr, ast.Name):
            return expr.id in scope.outside or (
                not local(expr.id, scope) and _outside(resolved(expr.id, scope.module))
            )
        if isinstance(expr, ast.Attribute):
            owner = self.class_of(expr.value, scope)
            if owner and expr.attr in self._library_attributes(owner):
                return True
            named = isinstance(expr.value, ast.Name) and not local(expr.value.id, scope)
            if named and _outside(resolved(ast.unparse(expr), scope.module)):
                return True
            return self.is_outside(expr.value, scope)
        if isinstance(expr, ast.Call):
            if self.is_outside(expr.func, scope):
                return True
            target = self.resolve(expr.func, scope)
            return bool(target) and self._returned(target)[1]
        return False

    def made(self, value: ast.expr, scope: Scope) -> Symbol | None:
        """As the dry path has it, else what the function called returns
        where it does not say (``-> Any``)."""
        if found := super().made(value, scope):
            return found
        call = unawaited(value)
        target = self.resolve(call.func, scope) if isinstance(call, ast.Call) else None
        return self._returned(target)[0] if target else None

    def _returned(self, function: Symbol) -> tuple[Symbol | None, bool]:
        """What ``function`` hands back: a project class, or a library's
        object, by its annotation, else by its ``return``s."""
        if function in self._handed_back:
            return self._handed_back[function]
        self._handed_back[function] = (None, False)  # it may call itself
        node, module = self.source.definition(function), self.index.get(function[0])
        if not isinstance(node, Def) or module is None:
            return None, False
        said = ast.unparse(node.returns) if node.returns else "Any"
        if said != "Any":
            found = None, self._says_outside(module, node.returns)
        else:
            scope = self.reading(function, module, node)
            returned = [
                n.value for n in ast.walk(node) if isinstance(n, ast.Return) and n.value
            ]
            found = (
                next((c for r in returned if (c := self.class_of(r, scope))), None),
                any(self.is_outside(r, scope) for r in returned),
            )
        self._handed_back[function] = found
        return found

    def _library_attributes(self, cls: Symbol) -> set[str]:
        """The attributes ``cls`` keeps a library's object under
        (``self._http = httpx.AsyncClient()``)."""
        if cls in self._outside:
            return self._outside[cls]
        found = self._outside[cls] = set()
        for symbol in self.source.methods(cls).values():
            node, module = (
                self.source.definition(symbol),
                self.index.get(symbol[0]),
            )
            if not isinstance(node, Def) or module is None:
                continue
            scope = self.reading(symbol, module, node)
            for statement in ast.walk(node):
                if isinstance(statement, ast.Assign):
                    targets, value = statement.targets, statement.value
                elif isinstance(statement, ast.AnnAssign) and statement.value:
                    targets, value = [statement.target], statement.value
                else:
                    continue
                ways = value.values if isinstance(value, ast.BoolOp) else [value]
                if any(self.is_outside(way, scope) for way in ways):
                    found |= {
                        t.attr
                        for t in targets
                        if isinstance(t, ast.Attribute)
                        and isinstance(t.value, ast.Name)
                        and t.value.id in SELF
                    }
        return found

    # Sessions ---------------------------------------------------------------

    def session(self, expr: ast.expr, scope: Reading) -> str | None:
        """Which session ``expr`` is, or carries: one opened here, by its
        name, or the one handed in."""
        if isinstance(expr, ast.Starred):
            return self.session(expr.value, scope)
        if self.is_outside(expr, scope):
            return None
        if isinstance(expr, ast.Name):
            if expr.id in scope.sessions:
                return scope.sessions[expr.id]
            if expr.id in SESSION_NAMES:
                return HANDED
        elif isinstance(expr, ast.Attribute) and expr.attr in SESSION_NAMES:
            return self.session(expr.value, scope) or HANDED
        cls = self.class_of(expr, scope)
        return HANDED if cls and self._carrying(cls) else None

    def _carrying(self, cls: Symbol) -> bool:
        """Whether ``cls`` works on a session it keeps (``self.db``)."""
        if cls not in self._carries:
            self._carries[cls] = any(
                isinstance(node, ast.Attribute)
                and node.attr in SESSION_NAMES
                and isinstance(node.value, ast.Name)
                and node.value.id == "self"
                for symbol in self.source.methods(cls).values()
                if (method := self.source.definition(symbol))
                for node in ast.walk(method)
            )
        return self._carries[cls]

    def given(self, call: ast.Call, scope: Reading) -> frozenset[str]:
        """The sessions ``call`` is handed, or its object carries."""
        given = passed(call)
        if isinstance(call.func, ast.Attribute):
            given.append(call.func.value)
        found = (self.session(expr, scope) for expr in given)
        return frozenset(s for s in found if s is not None)

    # What a call reaches ----------------------------------------------------

    @cached_property
    def _having(self) -> dict[str, list[Symbol]]:
        """The classes with an async method, by its name."""
        found: dict[str, list[Symbol]] = defaultdict(list)
        for module in self.modules():
            for function in module.functions:
                cls, _, name = function.qualname.rpartition(".")
                if cls and function.is_async:
                    found[name].append((module.name, cls))
        return found

    def _kinds_of(self, cls: Symbol, name: str) -> tuple[Symbol, ...]:
        """``cls``'s method ``name``, and each subclass's own; for a
        protocol, that of every class with all its methods."""
        if (cls, name) in self._kinds:
            return self._kinds[cls, name]
        source = self.source
        node, methods = source.definition(cls), source.methods(cls)
        protocol = isinstance(node, ast.ClassDef) and any(
            "Protocol" in ast.unparse(base) for base in node.bases
        )
        wanted = self._takes(methods[name]) if name in methods else []
        kinds = [cls] + [
            other
            for other in self._having.get(name, [])
            if other != cls
            and (
                source.methods(other).keys() >= methods.keys()
                and self._takes(source.methods(other)[name]) == wanted
                if protocol and name in methods
                else cls in dict(source.bases(other))
            )
        ]
        found = (source.method(kind, name) for kind in kinds)
        self._kinds[cls, name] = tuple(dict.fromkeys(m for m in found if m))
        return self._kinds[cls, name]

    def _takes(self, method: Symbol) -> list[str]:
        node = self.source.definition(method)
        return [a.arg for a, _ in parameters(node)] if isinstance(node, Def) else []

    def is_async(self, symbol: Symbol) -> bool:
        return isinstance(self.source.definition(symbol), ast.AsyncFunctionDef)

    def targets(self, func: ast.expr, scope: Reading) -> tuple[Symbol, ...]:
        """The project functions a call may run."""
        if isinstance(func, ast.Name) and func.id in scope.called:
            return (scope.called[func.id],)
        if isinstance(func, ast.Attribute):
            if cls := self.class_of(func.value, scope):
                return self._kinds_of(cls, func.attr)
        found = self.resolve(func, scope)
        return (found,) if found and self.is_function(found) else ()

    def opened(self, item: ast.withitem, scope: Reading) -> str | None:
        """The session a ``with`` opens, or whose transaction it begins, if
        it does: by the project's openers, or by what it is called."""
        name = getattr(item.optional_vars, "id", "")
        made = item.context_expr
        if self.is_outside(made, scope):
            return None
        if isinstance(made, ast.Call):
            if called(made.func) in OPENERS:
                return name or "own"
            if isinstance(made.func, ast.Attribute) and made.func.attr == "begin":
                return self.session(made.func.value, scope)
        return name if name in SESSION_NAMES else None


def _outside(name: str | None) -> bool:
    return name is not None and (
        name.partition(".")[0] in OUTSIDE or name in OUTSIDE_CLASSES
    )
