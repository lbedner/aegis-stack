"""Code that looks like it lives somewhere it does not: a function whose
frames say ``app/services/ai/talk.py``, for what reads where code is
(log attribution, ``edges``' callers)."""

from collections.abc import Callable
from typing import Any


def function_at(
    path: str, source: str, *, define: str = "def", **scope: Any
) -> Callable[..., Any]:
    """``def run(): <source>``, compiled as though from ``path``; ``scope``
    is what its source may name, ``define`` an ``async def`` where it
    awaits or yields to one that does."""
    namespace: dict[str, Any] = dict(scope)
    exec(compile(f"{define} run():\n{source}", path, "exec"), namespace)
    return namespace["run"]
