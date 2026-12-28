"""What ``aegis update`` reads off a project that never answered a question.

An older template asked fewer of them, and a question left unanswered takes
its default: the update would drop what the project clearly has. Only what is
found is reported, so an answer the project did give is never overwritten.
"""

from pathlib import Path
from typing import Any

import pytest

from aegis.core.feature_detection import (
    detect_existing_features,
    enable_required_components,
)
from tests._files import write_tree

COLLECTORS = "from x import GitHubTrafficCollector, PyPICollector\n"
FROM_COLLECTORS = {
    "include_insights": True,
    "insights_github": True,
    "insights_pypi": True,
    "insights_plausible": False,
    "insights_reddit": False,
}


def _env(host: str) -> str:
    return f"OLLAMA_BASE_URL=http://{host}:11434\n"


def _ollama(mode: str) -> dict[str, Any]:
    """Ollama is the inference component now, so a project that talks to one
    has that too, placed where its URL says."""
    return {
        "ollama_mode": mode,
        "include_inference": True,
        "inference_placement": mode,
    }


def _detected(project: Path, files: dict[str, str]) -> dict[str, Any]:
    write_tree(project, files)
    return detect_existing_features(project)


@pytest.mark.parametrize(
    ("path", "flag"),
    [
        ("app/services/auth/__init__.py", "include_auth"),
        ("app/services/ai/__init__.py", "include_ai"),
        ("app/services/comms/__init__.py", "include_comms"),
        ("app/services/insights/__init__.py", "include_insights"),
        ("app/services/payment/__init__.py", "include_payment"),
        ("app/services/blog/__init__.py", "include_blog"),
        ("app/core/db.py", "include_database"),
        ("app/components/worker/__init__.py", "include_worker"),
        ("app/components/scheduler/__init__.py", "include_scheduler"),
        ("traefik/traefik.yml", "include_ingress"),
        (
            "app/components/backend/middleware/logfire_tracing.py",
            "include_observability",
        ),
        # A redis project has no folder of its own: this is the file it owns.
        (
            "app/components/frontend/dashboard/cards/redis_card.py",
            "include_redis",
        ),
    ],
)
def test_a_part_is_known_by_its_files(tmp_path: Path, path: str, flag: str) -> None:
    assert _detected(tmp_path, {path: ""}) == {flag: True}


@pytest.mark.parametrize(
    ("files", "detected"),
    [
        ({}, {}),
        # The insight sources are those registered, where it is done now and
        # where it was done before.
        (
            {"app/services/insights/adapters/collectors/collection.py": COLLECTORS},
            FROM_COLLECTORS,
        ),
        ({"app/services/insights/collector_service.py": COLLECTORS}, FROM_COLLECTORS),
        ({".env": _env("host.docker.internal")}, _ollama("host")),
        ({".env": _env("ollama")}, _ollama("docker")),
        # Any other address is one the project reaches over the network.
        ({".env": _env("10.0.0.4")}, _ollama("host")),
        ({".env": "DATABASE_URL=postgresql://localhost/app\n"}, {}),
        ({".env": "# " + _env("ollama")}, {}),
        # The app reads .env; the example stands in only where there is none.
        ({".env.example": _env("ollama")}, _ollama("docker")),
        (
            {".env": _env("host.docker.internal"), ".env.example": _env("ollama")},
            _ollama("host"),
        ),
        (
            {
                "app/core/config.py": "class Settings:\n"
                "    FINANCE_PLAID: bool = True\n"
                "    FINANCE_SNAPTRADE: bool = False\n"
            },
            {"finance_plaid": True, "finance_snaptrade": False},
        ),
        ({"app/core/config.py": "class Settings:\n    DEBUG: bool = False\n"}, {}),
    ],
)
def test_an_option_is_known_by_what_the_files_say(
    tmp_path: Path, files: dict[str, str], detected: dict[str, Any]
) -> None:
    assert _detected(tmp_path, files) == detected


@pytest.mark.parametrize(
    ("answers", "enabled"),
    [
        ({"include_htmx": True, "include_deploy": False}, [("htmx", "deploy")]),
        ({"include_htmx": True, "include_deploy": True}, []),
        # Meetings needs the runner, not the runner meetings.
        (
            {"include_runner": True, "include_meetings": False},
            [("runner", "database")],
        ),
        # What it was asked for needs it: ``ai`` alone does not.
        ({"include_ai": True}, []),
        ({"include_ai": True, "ai_backend": "sqlite"}, [("ai", "database")]),
    ],
)
def test_an_update_adds_what_a_part_requires(
    answers: dict[str, Any], enabled: list[tuple[str, str]]
) -> None:
    """As init does."""
    added = {f"include_{required}": True for _, required in enabled}
    after = answers | added
    assert enable_required_components(answers) == enabled
    assert answers == after
