"""A value as the source says it, with nothing imported: a literal, a
module's top-level constant (followed through imports), an enum member,
strings joined or formatted, or one entry of a constant dict."""

import ast
from dataclasses import MISSING
from typing import Any

from app.core.source_functions import assigned
from app.core.source_index import Index, Symbol, resolve
from app.core.source_members import Source


class UnreadError(Exception):
    """A value the source does not say literally."""


class Constants:
    """The values ``index``'s modules say."""

    def __init__(self, index: Index) -> None:
        self.index = index
        self.source = Source(index)

    def assigned(self, module: str, name: str) -> ast.expr | None:
        """What ``module`` assigns ``name`` at its top level."""
        return assigned(self.index.tree(module), name)

    def constant(self, module: str, name: str) -> Any:
        return self.value(module, self.assigned(module, name))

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
        where, name = self.symbol(module, node.value)
        whole = self.assigned(where, name) if "." not in name else None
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
        where, name = self.symbol(module, node)
        if "." in name:  # a class's member
            return self.given((where, name.split(".", 1)[0]), name.split(".", 1)[1])
        return self.constant(where, name)

    def given(self, cls: Symbol, name: str) -> Any:
        """What a class, or its nearest base to say, sets ``name`` to."""
        return self.value(*(self.source.given(cls, name) or ("", None)))

    def symbol(self, module: str, node: ast.expr | None) -> tuple[str, str]:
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
