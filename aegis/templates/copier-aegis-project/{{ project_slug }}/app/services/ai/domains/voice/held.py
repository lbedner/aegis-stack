"""A table's rows held in this process (``Held``): what pronunciations,
delivery and the lines a voice model is told read as they speak, loaded
where the voice is read (``profiles._load_said``) and the seeds until then.
"""

from collections.abc import Mapping
from typing import Any, ClassVar, Generic, TypeVar

V = TypeVar("V")


# ponytail: one copy per process, kept current by its own loads and saves;
# with more than one webserver worker, reload per use or on a pub/sub nudge.
class Held(dict[str, V], Generic[V]):
    """Rows by key, starting as their seeds."""

    every: ClassVar[list["Held[Any]"]] = []

    def __init__(self, seeds: Mapping[str, V]) -> None:
        super().__init__(seeds)
        self.seeds = dict(seeds)
        Held.every.append(self)

    def use(self, rows: Mapping[str, V]) -> None:
        """``rows`` as what is held, from the next thing said."""
        self.clear()
        self.update(rows)

    def reseed(self) -> None:
        """The seeds again, as a process with no row read."""
        self.use(self.seeds)
