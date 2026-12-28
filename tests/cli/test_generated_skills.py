"""The skills a generated project ships: those of its parts, written for
them, pointing only at files it has."""

from __future__ import annotations

import re

import pytest

from .conftest import ProjectFactory

# A backtick-quoted, repo-relative path a shipped skill points at. Placeholder
# paths like `tests/api/test_<name>.py` do not match (the char class stops at
# `<`, so the closing backtick is never reached), so only concrete paths run.
_ROOTED_PATH = re.compile(r"`((?:app|tests|alembic)/[A-Za-z0-9_./-]+)`")

# Skills every stack ships (backend is core).
_ALWAYS = {
    "add-agent-tool",
    "add-api-endpoint",
    "add-cli-command",
    "change-the-stack",
    "plan-with-the-twin",
}

# How each worker backend is handed a task.
_ENQUEUES = {
    "arq": "arq runs it from that queue's function list",
    "dramatiq": "`.send(...)`",
    "taskiq": "`.kiq(...)`",
}


@pytest.mark.parametrize(
    ("stack", "extra", "worker"),
    [
        ("base", set(), None),
        # auth pulls in migrations.
        (
            "base_with_auth_service",
            {"protect-an-endpoint", "add-model-and-migration"},
            None,
        ),
        ("base_with_scheduler", {"add-scheduled-job"}, None),
        ("base_with_worker", {"add-background-job"}, "arq"),
        ("base_with_worker_dramatiq", {"add-background-job"}, "dramatiq"),
        ("base_with_worker_taskiq", {"add-background-job"}, "taskiq"),
    ],
)
def test_a_stack_ships_the_skills_of_its_parts(
    stack: str, extra: set[str], worker: str | None, project_factory: ProjectFactory
) -> None:
    project = project_factory(stack)
    files = (project / ".claude" / "skills").glob("*/SKILL.md")
    skills = {file.parent.name: file.read_text() for file in files}

    assert skills.keys() == _ALWAYS | extra
    for name, text in skills.items():
        assert "{%" not in text, name
        named = _ROOTED_PATH.findall(text)
        assert [path for path in named if not (project / path).exists()] == [], name
    if worker:
        job = " ".join(skills["add-background-job"].split())
        assert f"Background work runs on the {worker} worker" in job
        assert [w for w, how in _ENQUEUES.items() if how in job] == [worker]
