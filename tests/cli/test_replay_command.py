"""The command ``aegis init`` prints at its end: the one line that builds the
same stack again with no questions asked. It is pasted into a shell, so what
is chosen must come back to ``--components``/``--services`` unchanged.
"""

import pytest

from aegis.commands.init import _print_replay
from aegis.core.selection import build_replay_command


@pytest.mark.parametrize(
    ("components", "services", "options"),
    [
        ([], [], ""),
        # In every project, so not named.
        (["backend", "frontend", "redis"], [], '--components "redis" '),
        (["backend"], ["blog"], '--services "blog" '),
        ([], ["finance[plaid]"], '--services "finance[plaid]" '),
        (
            ["redis", "worker[taskiq]", "scheduler[postgres]", "database[postgres]"],
            ["auth[rbac]", "ai[memory,pydantic-ai,public,rag]"],
            '--components "redis,worker[taskiq],scheduler[postgres],database[postgres]" '
            '--services "auth[rbac],ai[memory,pydantic-ai,public,rag]" ',
        ),
        # A service can bring a plain twin of a configured component: each is
        # named once, as configured, whichever came first.
        (
            ["scheduler[postgres]", "database", "database[postgres]", "scheduler"],
            [],
            '--components "scheduler[postgres],database[postgres]" ',
        ),
    ],
)
def test_the_command(components: list[str], services: list[str], options: str) -> None:
    assert (
        build_replay_command("demo", components, services)
        == f"uvx aegis-stack init demo {options}--no-interactive"
    )


def test_it_is_printed_on_one_line_brackets_and_all(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Rich reads ``[taskiq]`` as a style and drops it, and breaks a long
    line at the terminal's width."""
    chosen = ["worker[taskiq]", "scheduler[postgres]"], ["auth[org]", "ai[rag]"]
    _print_replay("demo", *chosen, "3.13")
    assert build_replay_command("demo", *chosen, "3.13") in capsys.readouterr().out
