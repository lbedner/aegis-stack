"""Adding a part renders again what the other installed ones own.

A part's file is copied as the part is added. One that branches on another
part kept that first render: ``add-service auth`` left a finance project's
models with no owner keys (#1217), and six routers with no sign-in. So those
on disk go before the engine, which writes the ones that come out different.
"""

import pytest

from aegis.core.component_files import get_component_files, get_cross_spec_scope

FINANCE = "app/services/finance/models/base.py"
SCHEDULER_API = "app/components/backend/api/scheduler.py"
SCHEDULER = "app/components/scheduler/main.py"
AUTH = next(p for p in get_component_files("auth", full=True) if "services/auth" in p)
SHARED, ANSWERS = "app/core/config.py", ".copier-answers.yml"
SHIPPED = [FINANCE, SCHEDULER_API, SCHEDULER, AUTH, SHARED, ANSWERS]


@pytest.mark.parametrize(
    ("on_disk", "added", "scope"),
    [
        ({FINANCE, SCHEDULER_API}, "auth", {FINANCE, SCHEDULER_API}),
        ({SCHEDULER}, "worker", {SCHEDULER}),
        # What is not installed is not brought by adding something else.
        (set(), "auth", set()),
        # Its own were just copied.
        ({AUTH, FINANCE}, "auth", {FINANCE}),
        # No part's own, and Copier's.
        ({SHARED, ANSWERS}, "auth", set()),
    ],
)
def test_the_other_parts_files_on_disk(
    on_disk: set[str], added: str, scope: set[str]
) -> None:
    found = get_cross_spec_scope(SHIPPED, on_disk.__contains__, operated=added)
    assert set(found) == scope
