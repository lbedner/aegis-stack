"""#1029. Updating across a template version that changes runtime behavior
must say so, and name the setting that restores the old behavior.

Nothing here is derived from a diff. Each entry is declared by the author at
release time and filtered against the project's answers - "does this stack
have the component the change touches?" - and the update's version range.
That is the whole design: a human wrote the line, the code only decides
whether to show it.
"""

from __future__ import annotations

from typing import Any

import pytest
from packaging.version import parse

from aegis.core.behavior_changes import BEHAVIOR_CHANGES, behavior_changes_for

AUTH = {"include_auth": True}
PERSISTED = {"include_scheduler": True, "scheduler_backend": "postgres"}
IN_MEMORY = PERSISTED | {"scheduler_backend": "memory"}
# The auth service's login gate, and the scheduler's sweep of orphaned jobs.
AUTH_GATE, SWEEP = "0.6.12", "0.7.0"


@pytest.mark.parametrize(
    ("since", "to", "answers", "told"),
    [
        ("0.6.11", "0.10.1", AUTH, [AUTH_GATE]),
        # Already past it, or not there yet.
        (AUTH_GATE, "0.11.1", AUTH, []),
        ("0.6.10", "0.6.11", AUTH, []),
        # The stack has nothing the change touches: a memory-backed
        # scheduler keeps no jobs to lose.
        ("0.6.11", "0.10.1", {"include_auth": False}, []),
        ("0.6.13", "0.10.1", PERSISTED, [SWEEP]),
        ("0.6.13", "0.10.1", IN_MEMORY, []),
        # An rc sorts before its release: it has not crossed the gate yet.
        ("0.6.12-rc1", "0.6.12", AUTH, [AUTH_GATE]),
        # A dev-mode init's version cannot be placed on the line. A notice
        # nobody needed beats a silent behavior flip.
        ("HEAD", "0.10.1", AUTH, [AUTH_GATE]),
    ],
)
def test_what_an_update_says(
    since: str, to: str, answers: dict[str, Any], told: list[str]
) -> None:
    changes = behavior_changes_for(from_version=since, to_version=to, answers=answers)
    assert [change.since for change in changes] == told


def test_every_entry_has_a_version_a_message_and_a_condition() -> None:
    for change in BEHAVIOR_CHANGES:
        parse(change.since)  # raises if not a version
        assert change.message.strip()
        assert not change.when({}), f"{change.since}: fires for every stack"


def test_the_auth_gate_names_its_way_out() -> None:
    (gate,) = (c for c in BEHAVIOR_CHANGES if c.since == AUTH_GATE)
    assert gate.restore is not None and "AUTH_ENABLED=false" in gate.restore
