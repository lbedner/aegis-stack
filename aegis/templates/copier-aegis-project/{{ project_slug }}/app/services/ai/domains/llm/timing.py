"""Where a turn's time went, for its reply to keep (``timing``): the engine
reading its prompt (until the first token of each model request), the model
thinking, writing (its answer and its calls), and the tools it ran.

A cold local model read its prompt for 319s and thought for 4s (2026-11-23);
only the total was kept, so a slow read looked like a slow model. One clock
over the turn's stream events, the same for every engine: Ollama's OpenAI
endpoint reports no timings of its own. A LangChain turn streams no such
events, so its whole time stays the read and nothing is split.
"""

from collections.abc import Callable
import time

READ, THINK, WRITE, TOOLS = "read_ms", "think_ms", "write_ms", "tools_ms"


def output_ms(timing: dict[str, int]) -> int:
    """The model's own output time: thinking and writing."""
    return timing[THINK] + timing[WRITE]


def tokens_per_second(
    output_tokens: int, output_ms: float | None, turn_ms: float
) -> float | None:
    """Output tokens over the model's own output time, not the prompt read
    or the tools; over the whole turn where it was not timed."""
    over = output_ms or turn_ms
    if output_tokens <= 0 or over <= 0:
        return None
    return output_tokens * 1000 / over


class TurnClock:
    """Each stretch of a turn, by the event that starts it."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._phase = READ
        self._began = self._since = clock()
        self._running = 0  # calls not back yet
        self._spent: dict[str, float] = dict.fromkeys((READ, THINK, WRITE, TOOLS), 0.0)

    def _enter(self, phase: str) -> None:
        now = self._clock()
        self._spent[self._phase] += now - self._since
        self._phase, self._since = phase, now

    def observe(self, event: object) -> None:
        from pydantic_ai.messages import (
            FunctionToolCallEvent,
            FunctionToolResultEvent,
            PartStartEvent,
            ThinkingPart,
        )

        if isinstance(event, PartStartEvent):
            self._enter(THINK if isinstance(event.part, ThinkingPart) else WRITE)
        elif isinstance(event, FunctionToolCallEvent):
            self._running += 1
            self._enter(TOOLS)
        elif isinstance(event, FunctionToolResultEvent):
            self._running = max(self._running - 1, 0)
            if not self._running:
                self._enter(READ)  # the next request reads the results

    @property
    def elapsed_ms(self) -> float:
        """The whole turn, to its last reading (``spent``), unrounded."""
        return (self._since - self._began) * 1000

    def spent(self) -> dict[str, int]:
        """Milliseconds per phase, to now."""
        self._enter(self._phase)
        return {phase: round(seconds * 1000) for phase, seconds in self._spent.items()}
