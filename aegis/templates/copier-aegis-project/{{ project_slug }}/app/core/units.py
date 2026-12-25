"""A unit of work said where it starts.

A service function takes its session from its caller. One reached from where
no session is held (a voice provider saying a line) starts its own, and says
so with ``unit_of_work``, which the service pattern reads.
"""

from collections.abc import Callable
from typing import Any, TypeVar

F = TypeVar("F", bound=Callable[..., Any])


def unit_of_work(function: F) -> F:  # noqa: UP047
    """``function`` opens the one session of its unit of work."""
    return function
