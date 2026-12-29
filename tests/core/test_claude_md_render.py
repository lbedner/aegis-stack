"""The CLAUDE.md a project gets: about what it has, and nothing it has not."""

from typing import Any

import pytest

from tests.core._compose import render
from tests.core.conftest import maximal_answers


def _claude_md(**answers: Any) -> str:
    return render("CLAUDE.md.jinja", project_name="Acme App", **answers)


def _sections(text: str) -> set[str]:
    return {line[3:] for line in text.splitlines() if line.startswith("## ")}


@pytest.mark.parametrize(
    ("answers", "section", "says"),
    [
        (
            {"include_database": True},
            "Database",
            ["alembic", "queryspy(allow_n_plus_one"],
        ),
        (
            {"include_worker": True, "worker_backend": "arq"},
            "Worker",
            ["the arq backend"],
        ),
        (
            {"include_worker": True, "worker_backend": "dramatiq"},
            "Worker",
            ["the dramatiq backend"],
        ),
        (
            {"include_worker": True, "worker_backend": "taskiq"},
            "Worker",
            ["the taskiq backend"],
        ),
        ({"include_scheduler": True}, "Scheduler", ["add-scheduled-job"]),
        ({"include_auth": True}, "Authentication", ["protect-an-endpoint"]),
        ({"ai_evals": True, "ai_backend": "sqlite"}, "Evals", ["`make evals`"]),
        ({"ai_evals": True, "ai_backend": "memory"}, "Evals", ["`make evals-ci`"]),
    ],
)
def test_a_part_adds_its_own_section(
    answers: dict[str, Any], section: str, says: list[str]
) -> None:
    base, text = _claude_md(), _claude_md(**answers)
    assert _sections(text) - _sections(base) == {section}
    assert [each for each in says if each not in text] == []


def test_evals_that_keep_no_runs_have_no_command_for_one() -> None:
    assert "`make evals`" not in _claude_md(ai_evals=True, ai_backend="memory")


def test_every_project_is_told_how_to_change_it() -> None:
    text = _claude_md()
    for each in ("Acme App", "make check", ".env.ports", "aegis add", "aegis update"):
        assert each in text
    assert ".claude/skills/" in text


def test_it_is_plain_text_with_nothing_of_ours_in_it() -> None:
    text = render("CLAUDE.md.jinja", **maximal_answers())
    assert [c for c in text if c in "\u2013\u2014" or ord(c) >= 0x2600] == []
    ours = ("pulse", "overseer", "aegis-stack#", "sk-")
    assert [each for each in ours if each in text.lower()] == []
