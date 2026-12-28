"""A shared template renders the same for an in-tree service switched on by
its ``include_*`` answer as for the same service among ``_plugins``.

So the ``{% for p in _plugins %}`` loops emit byte for byte what the
``{% if include_x %}`` blocks do: a wiring entry dropped, an alias reordered
or whitespace drift shows as a diff.
"""

from __future__ import annotations

from typing import Any

import pytest

from aegis.core.component_files import get_copier_defaults
from aegis.core.plugins.composer import PLUGINS_ANSWER_KEY, serialize_plugin_to_answer
from aegis.core.services import SERVICES
from tests.core._compose import render

ALL = ("auth", "ai", "blog", "comms", "insights", "payment")
DASHBOARD = "app/components/frontend/dashboard"
SERVICES_IN = {
    "app/components/backend/api/routing.py": ALL,
    "app/components/backend/api/deps.py": ("auth", "blog", "insights", "payment"),
    f"{DASHBOARD}/cards/__init__.py": ALL,
    f"{DASHBOARD}/modals/__init__.py": ALL,
    # Not insights: its modals are evicted from the cache to load fresh data,
    # which is behaviour and not wiring.
    f"{DASHBOARD}/modal_registry.py": ("auth", "ai", "blog", "comms", "payment"),
    # Not ai, whose deps are worked out at render time from its framework and
    # providers; nor insights, which has no block here.
    "pyproject.toml": ("auth", "blog", "comms", "payment"),
}


@pytest.mark.parametrize(
    ("path", "service"),
    [(path, service) for path, services in SERVICES_IN.items() for service in services],
)
def test_a_service_renders_the_same_as_a_plugin(path: str, service: str) -> None:
    # deps.py is empty without a database.
    base: dict[str, Any] = {"include_database": path.endswith("deps.py")}
    entry = serialize_plugin_to_answer(
        SERVICES[service],
        plugin_options=None,
        project_answers=get_copier_defaults() | base,
    )
    template = f"{path}.jinja"
    included = render(template, **base, **{f"include_{service}": True})
    assert included == render(template, **base, **{PLUGINS_ANSWER_KEY: [entry]})
    assert included != render(template, **base), "neither of them adds a thing"
