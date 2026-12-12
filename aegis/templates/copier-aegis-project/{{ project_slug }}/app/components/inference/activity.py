"""
Inference model activity tracker.

Ephemeral, in-process record of models moving in and out of the inference
server's memory: the moves on the Activity tab, beside the turns the
engine served (those are the ledger's, and keep). Deliberately memory-only
(a bounded deque, same shape as the system activity feed): a move answers
"what just happened", not an audit question, so events reset with the
process.

Events arrive two ways:

- ``record_loaded`` / ``record_unloaded``: explicit calls this app made
  through the engine's ``move`` (the dashboard's Load/Unload buttons).
- ``observe``: a diff of the running-model set taken on every reading of
  the inference sampler. This is how idle evictions (``keep_alive`` expiry) and loads
  triggered outside the app get noticed - no engine has an event API, so
  polling is the only signal.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from app.core.time import utcnow

ActivityAction = Literal["loaded", "unloaded", "evicted"]


@dataclass
class ActivityEvent:
    """A single model transition in or out of the server's memory."""

    action: ActivityAction
    model: str
    vram_gb: float | None  # VRAM the model held, when known
    detected: bool  # True when inferred from a poll diff, not an app call
    timestamp: datetime = field(default_factory=utcnow)  # the ledger's clock


class ActivityTracker:
    """Bounded, in-memory log of model load/unload/eviction events."""

    def __init__(self, max_events: int = 50, stale_grace_seconds: float = 30.0) -> None:
        self._events: deque[ActivityEvent] = deque(maxlen=max_events)
        # name -> VRAM GB for models believed warm. None until the first
        # observation: models already warm when the process started predate
        # the tracker, and fabricating "loaded" events for them would lie
        # about when they loaded.
        self._known: dict[str, float] | None = None
        # The server's running list (Ollama's /api/ps) lags explicit actions by a few seconds (an
        # unloaded model stays listed briefly; a loading one may be missing).
        # Observations that contradict an explicit action inside this window
        # are treated as that stale data, not as real transitions - without
        # it every App unload grows a phantom "loaded then evicted" pair.
        # Cost: a genuine transition inside the window is noticed one poll
        # after the window closes instead of immediately.
        self._stale_grace_seconds = stale_grace_seconds
        # model name -> (last explicit action, when it happened)
        self._recent: dict[str, tuple[ActivityAction, datetime]] = {}

    def record_loaded(self, model: str) -> None:
        """Record a load this app performed."""
        self._push(ActivityEvent("loaded", model, None, detected=False))
        self._recent[model] = ("loaded", utcnow())
        if self._known is not None:
            # VRAM is unknown until the next poll; 0.0 marks it pending so
            # observe() treats the model as already known (no duplicate event).
            self._known.setdefault(model, 0.0)

    def record_unloaded(self, model: str) -> None:
        """Record an unload this app performed."""
        vram = self._known.pop(model, None) if self._known is not None else None
        self._push(ActivityEvent("unloaded", model, vram or None, detected=False))
        self._recent[model] = ("unloaded", utcnow())

    def observe(self, running: dict[str, float]) -> None:
        """Diff the currently running models against the previous poll.

        Args:
            running: Mapping of model name to VRAM GB from the server's
                running list. Models that appeared are recorded as loads,
                models that vanished as evictions. Anything this app
                loaded or unloaded itself was already recorded explicitly
                and is not double-counted, including the few seconds where
                ``/api/ps`` still reports the pre-action state.
        """
        if self._known is None:
            self._known = dict(running)
            return

        current = dict(running)
        for name in list(current):
            if name not in self._known and self._is_stale(name, "unloaded"):
                # Still listed right after our own unload: stale data, not
                # a load. Drop it so no event fires now and its later
                # disappearance is not an eviction either.
                del current[name]
        for name, vram in current.items():
            if name not in self._known:
                self._push(ActivityEvent("loaded", name, vram, detected=True))
        for name, vram in self._known.items():
            if name not in current:
                if self._is_stale(name, "loaded"):
                    # Not listed yet right after our own load: keep believing
                    # it is warm instead of reporting a phantom eviction.
                    current[name] = vram
                    continue
                self._push(ActivityEvent("evicted", name, vram or None, detected=True))

        self._known = current
        self._backfill_vram(running)

    def events(self) -> list[ActivityEvent]:
        """Recent events, newest first."""
        return list(self._events)

    def _push(self, event: ActivityEvent) -> None:
        self._events.appendleft(event)

    def _is_stale(self, model: str, action: ActivityAction) -> bool:
        """Whether an observation contradicting ``action`` is inside the grace window."""
        recent = self._recent.get(model)
        if recent is None:
            return False
        last_action, when = recent
        if last_action != action:
            return False
        return (utcnow() - when).total_seconds() < self._stale_grace_seconds

    def _backfill_vram(self, running: dict[str, float]) -> None:
        # An explicit load records before VRAM is measurable; fill it in
        # from the first poll that sees the model warm.
        for event in self._events:
            if event.action == "loaded" and event.vram_gb is None:
                vram = running.get(event.model)
                if vram:
                    event.vram_gb = vram


# Module-level singleton: the dashboard frontend and the API run in the
# same process, so the inference sampler (writer) and the modal and the
# Overseer Activity tab (readers) see the same instance.
_tracker: ActivityTracker | None = None


def get_inference_activity() -> ActivityTracker:
    """Get the process-wide activity tracker (creates it if needed)."""
    global _tracker
    if _tracker is None:
        _tracker = ActivityTracker()
    return _tracker
