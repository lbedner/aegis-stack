"""What the app declares, read from its source with nothing imported: the
tools it registers, its scheduled jobs, the Redis key families it keeps,
its change types and the secrets its parts read. The same nodes the model
finds by importing the app (``system``), so a tree that is not running
reads the same; ``tests/core/test_ontology_declarations.py`` holds the two
to each other in every stack.

A value is read where the source says it: a literal, a module's top-level
constant (followed through imports), an enum member, strings joined or
formatted, or one entry of a constant dict. Anything else (a declaration
built in a loop) is not read, and the test names it."""

import ast
from collections.abc import Callable, Iterator
from dataclasses import MISSING, dataclass, fields
from typing import Any

from app.core.constants import ComponentName
from app.core.key_family import KeyFamily
from app.core.ontology.model import (
    ChangeNode,
    JobNode,
    KeysNode,
    Kind,
    ToolNode,
    node_id,
)
from app.core.secrets import Secret
from app.core.source_functions import arguments, assigned, called
from app.core.source_index import Index, Module, resolve
from app.core.tools import RegisteredTool

Owned = Callable[[str], str | None]  # a module -> the node owning it

# The scheduler's own job, and the module that runs it.
HEARTBEAT = "app.components.scheduler.heartbeat"


class UnreadError(Exception):
    """A value the source does not say literally: its declaration is not
    read."""


# The fields of each dataclass the twin reads, each its default where it is
# not given; the rest (callables, what a page shows) are left to theirs.
_PLAIN: dict[type, set[str]] = {
    RegisteredTool: {"name", "effect", "admin"},
    KeyFamily: {"pattern", "kind", "name", "purpose", "owner", "db"},
    Secret: {"name", "owner", "label", "secret"},
}


@dataclass(frozen=True)
class Declarations:
    tools: list[ToolNode]
    jobs: list[JobNode]
    keys: list[KeysNode]
    changes: list[ChangeNode]
    secrets: list[Secret]


def read(index: Index, owned: Owned) -> Declarations:
    """Every declaration in ``index``'s ``app`` modules, each owned by the
    node ``owned`` names for its module."""
    reader = _Reader(index, owned)
    return Declarations(
        tools=reader.tools(),
        jobs=reader.jobs(),
        keys=reader.keys(),
        changes=reader.changes(),
        secrets=reader.secrets(),
    )


def schedule_of(trigger: dict[str, Any]) -> str:
    """A trigger as written: ``trigger=cron hour=3``."""
    return " ".join(f"{k}={v}" for k, v in trigger.items())


def keys_node(family: KeyFamily, owner: str, module: str) -> KeysNode:
    """A key family as the model's node."""
    return KeysNode(
        name=family.pattern,
        title=family.name,
        purpose=family.purpose,
        type=family.kind,
        db=family.db,
        owner=owner,
        module=module,
    )


class _Reader:
    def __init__(self, index: Index, owned: Owned) -> None:
        self.index = index
        self.owned = owned

    # --- what each kind is declared as --------------------------------------

    def tools(self) -> list[ToolNode]:
        found = []
        for module, call in self._calls("register_tool"):
            try:
                given = self.made(module, call, RegisteredTool, ("name", "func"))
                where = self.defined_in(module, call, ("name", "func"), "func")
            except UnreadError:
                continue
            found.append(
                ToolNode(
                    name=given["name"],
                    effect=given["effect"],
                    admin=given["admin"],
                    **self.placed(where),
                )
            )
        return found

    def jobs(self) -> list[JobNode]:
        """The services' jobs and the scheduler's heartbeat: none without a
        scheduler, which alone runs them."""
        if HEARTBEAT not in self.index:
            return []
        beat = JobNode(
            name=self.constant(HEARTBEAT, "HEARTBEAT_JOB_ID"),
            schedule=schedule_of(self.constant(HEARTBEAT, "HEARTBEAT_TRIGGER")),
            **self.placed(HEARTBEAT),
        )
        jobs = []
        positional = ("func", "id", "name", "trigger")
        for module, call in self._declared("JOBS", "ServiceJob"):
            if not module.endswith(".scheduled_jobs"):
                continue
            try:
                name, trigger = (
                    self.value(module, arguments(call, positional)[f])
                    for f in ("id", "trigger")
                )
                where = self.defined_in(module, call, positional, "func")
            except (UnreadError, KeyError):
                continue
            jobs.append(
                JobNode(name=name, schedule=schedule_of(trigger), **self.placed(where))
            )
        return [*jobs, beat]

    def keys(self) -> list[KeysNode]:
        redis = node_id(Kind.COMPONENT, ComponentName.CACHE)
        found = []
        for module, call in self._declared("REDIS_KEYS", "KeyFamily"):
            positional = ("pattern", "kind", "name", "purpose", "owner")
            try:
                family = KeyFamily(**self.made(module, call, KeyFamily, positional))
            except UnreadError:
                continue
            found.append(keys_node(family, self.owned(module) or redis, module))
        return found

    def changes(self) -> list[ChangeNode]:
        found = []
        for module, call in self._calls("register"):
            executor = call.args[0] if call.args else None
            if (
                not isinstance(executor, ast.Call)
                or called(executor.func) != "ChangeExecutor"
            ):
                continue
            given = arguments(executor, ("change_type", "title"))
            try:
                name, title = (
                    self.value(module, given[f]) for f in ("change_type", "title")
                )
                description = self.value(module, given.get("description"), "")
                where = self.defined_in(module, executor, (), "execute")
                table = self.table(module, given.get("object"))
            except (UnreadError, KeyError):
                continue
            found.append(
                ChangeNode(
                    name=name,
                    title=title,
                    description=description,
                    object=node_id(Kind.OBJECT, table) if table else None,
                    **self.placed(where),
                )
            )
        return found

    def secrets(self) -> list[Secret]:
        found = []
        for module, call in self._declared("SECRETS", "Secret"):
            positional = ("name", "owner", "label", "secret")
            try:
                found.append(
                    Secret(**self.made(module, call, Secret, positional), module=module)
                )
            except UnreadError:
                continue
        return found

    # --- finding them -------------------------------------------------------

    def _modules(self, word: str) -> Iterator[Module]:
        """The app's modules whose source names ``word``."""
        found = self.index.naming(word, tests=False)
        return (m for m in found if m.name.split(".")[0] == "app")

    def _calls(self, name: str) -> Iterator[tuple[str, ast.Call]]:
        """Each call by ``name`` in the app's modules, with its module."""
        for module in self._modules(name):
            tree = self.index.tree(module.name)
            if tree is None:
                continue
            gated = any("find_spec" in line for line in module.lines)
            gone = self._gated_off(tree) if gated else set()
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and called(node.func) == name
                    and id(node) not in gone
                ):
                    yield module.name, node

    def _gated_off(self, tree: ast.Module) -> set[int]:
        """The calls under an ``if find_spec("app.x"):`` whose module is
        not in the tree: made only where it is."""
        return {
            id(call)
            for gate in ast.walk(tree)
            if isinstance(gate, ast.If)
            and isinstance(gate.test, ast.Call)
            and called(gate.test.func) == "find_spec"
            and not self._present(gate.test)
            for stmt in gate.body
            for call in ast.walk(stmt)
            if isinstance(call, ast.Call)
        }

    def _present(self, find_spec: ast.Call) -> bool:
        try:
            return self.value("", find_spec.args[0]) in self.index
        except (UnreadError, IndexError):
            return False

    def _declared(self, constant: str, made_by: str) -> Iterator[tuple[str, ast.Call]]:
        """The calls to ``made_by`` making up each module's top-level
        ``constant`` (both branches of a conditional one); none where it is
        built otherwise, as by a loop."""
        for module in self._modules(constant):
            if constant not in module.defined:
                continue
            value = self._assigned(module.name, constant)
            branches = (
                [value.body, value.orelse] if isinstance(value, ast.IfExp) else [value]
            )
            for branch in branches:
                for item in (
                    branch.elts if isinstance(branch, ast.Tuple | ast.List) else ()
                ):
                    if isinstance(item, ast.Call) and called(item.func) == made_by:
                        yield module.name, item

    def _assigned(self, module: str, name: str) -> ast.expr | None:
        """What ``module`` assigns ``name`` at its top level."""
        tree = self.index.tree(module)
        return assigned(tree.body, name) if tree else None

    # --- reading a value ----------------------------------------------------

    def made(
        self, module: str, call: ast.Call, cls: type, positional: tuple[str, ...]
    ) -> dict[str, Any]:
        """The ``positional`` fields and any defaulted ones given, of the
        dataclass ``call`` makes, read: each its default where not given."""
        given = arguments(call, positional)
        made = {}
        for field in fields(cls):
            if field.name in given and field.name in _PLAIN[cls]:
                made[field.name] = self.value(module, given[field.name])
            elif field.name in given or field.name not in _PLAIN[cls]:
                continue
            elif field.default is MISSING:
                raise UnreadError(f"{field.name} not given")
            else:
                made[field.name] = field.default
        return made

    def constant(self, module: str, name: str) -> Any:
        return self.value(module, self._assigned(module, name))

    def value(self, module: str, node: ast.expr | None, default: Any = MISSING) -> Any:
        """``node`` as the value the source says it is, in ``module``;
        ``default`` where it is not given. Raises ``UnreadError`` where it is
        not literal."""
        if node is None:
            if default is MISSING:
                raise UnreadError("not given")
            return default
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Tuple | ast.List):
            return tuple(self.value(module, e) for e in node.elts)
        if isinstance(node, ast.Dict):
            if None in node.keys:  # ``**spread``
                raise UnreadError("a spread dict")
            return {
                self.value(module, k): self.value(module, v)
                for k, v in zip(node.keys, node.values, strict=True)
            }
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add | ast.Mult):
            left, right = self.value(module, node.left), self.value(module, node.right)
            return left + right if isinstance(node.op, ast.Add) else left * right
        if isinstance(node, ast.JoinedStr):
            return "".join(str(self.value(module, p)) for p in node.values)
        if isinstance(node, ast.FormattedValue):
            return self.value(module, node.value)
        if isinstance(node, ast.Subscript):  # ``PROTOCOL["requests"]``
            return self._entry(module, node)
        if isinstance(node, ast.Call):
            return self._formatted(module, node)
        return self._named(module, node)

    def _entry(self, module: str, node: ast.Subscript) -> Any:
        """One entry of a constant dict, read alone: the rest of the dict
        need not be literal."""
        key = self.value(module, node.slice)
        where, name = self._symbol(module, node.value)
        whole = self._assigned(where, name) if "." not in name else None
        if not isinstance(whole, ast.Dict):
            raise UnreadError("not a dict")
        for k, v in zip(whole.keys, whole.values, strict=True):
            if k is not None and self.value(where, k) == key:
                return self.value(where, v)
        raise UnreadError(f"no {key!r}")

    def _formatted(self, module: str, call: ast.Call) -> Any:
        """``KEY.format(name="*")``, its string and arguments read."""
        if not isinstance(call.func, ast.Attribute) or call.func.attr != "format":
            raise UnreadError("a call")
        text = self.value(module, call.func.value)
        args = [self.value(module, a) for a in call.args]
        kwargs = {k.arg: self.value(module, k.value) for k in call.keywords if k.arg}
        return text.format(*args, **kwargs)

    def _named(self, module: str, node: ast.expr) -> Any:
        """A top-level constant (``KEY``), one in another module or class
        (``keys.KEY``, ``ComponentName.CACHE``), followed to its value."""
        where, name = self._symbol(module, node)
        if "." in name:  # a class's member
            return self.value(where, self._member(where, *name.split(".", 1)))
        return self.constant(where, name)

    def _member(self, module: str, cls: str, member: str) -> ast.expr | None:
        tree = self.index.tree(module)
        for node in tree.body if tree else ():
            if isinstance(node, ast.ClassDef) and node.name == cls:
                return assigned(node.body, member)
        return None

    def _symbol(self, module: str, node: ast.expr | None) -> tuple[str, str]:
        """What a name or ``a.b`` means in ``module``: its module, and the
        name there (``Class.member`` for a class's)."""
        found = None
        if isinstance(node, ast.Name):
            found = resolve(self.index, module, node.id)
        elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            head = resolve(self.index, module, node.value.id)
            if head and head[1] is None:  # a module: its member
                found = resolve(self.index, head[0], node.attr)
            elif head:
                found = (head[0], f"{head[1]}.{node.attr}")
        if found is None or found[1] is None:
            raise UnreadError("not a name the tree defines")
        return found[0], found[1]

    def defined_in(
        self, module: str, call: ast.Call, positional: tuple[str, ...], arg: str
    ) -> str:
        """The module defining the function ``call`` is given as ``arg``."""
        return self._symbol(module, arguments(call, positional).get(arg))[0]

    def table(self, module: str, node: ast.expr | None) -> str | None:
        """The table of the model class ``node`` names: its
        ``__tablename__``, else SQLModel's default, its class name lowered;
        None where no class is given."""
        if node is None:
            return None
        where, cls = self._symbol(module, node)
        named = self._member(where, cls, "__tablename__")
        return cls.lower() if named is None else self.value(where, named)

    def placed(self, module: str) -> dict[str, str | None]:
        return {"owner": self.owned(module), "module": module}
