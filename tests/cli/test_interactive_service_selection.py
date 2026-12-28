"""What ``aegis add-service`` offers a project when asked nothing, and what
each answer selects."""

from pathlib import Path
from typing import Any
from unittest.mock import patch

import yaml

from aegis.cli.interactive import interactive_service_selection
from aegis.core.services import SERVICES

EVERY = [True] * len(SERVICES)
NONE = [False] * len(SERVICES)


def _asked(
    project: Path, confirms: list[bool], auth_level: str = "basic", **answers: Any
) -> tuple[list[str], list[str]]:
    """The services selected, and the prompts shown, in a project with
    ``answers`` where each prompt gets the next of ``confirms``."""
    (project / ".copier-answers.yml").write_text(yaml.safe_dump(answers))
    with (
        patch("aegis.cli.interactive.typer.confirm", side_effect=confirms) as confirm,
        patch(
            "aegis.cli.interactive.interactive_auth_service_config",
            return_value=auth_level,
        ),
    ):
        selected = interactive_service_selection(project)
    return selected, [call.args[0] for call in confirm.call_args_list]


def test_every_registered_service_is_offered(tmp_path: Path) -> None:
    """By its plain name, but for auth, which is asked for its level."""
    selected, _ = _asked(tmp_path, EVERY)
    assert sorted(selected) == sorted({*SERVICES, "auth[basic]"} - {"auth"})


def test_only_what_is_accepted_is_selected(tmp_path: Path) -> None:
    assert _asked(tmp_path, NONE)[0] == []
    # Auth is asked first.
    assert _asked(tmp_path, [True, *NONE[1:]], "rbac")[0] == ["auth[rbac]"]


def test_a_service_the_project_has_is_not_offered(tmp_path: Path) -> None:
    _, before = _asked(tmp_path, NONE)
    selected, prompts = _asked(tmp_path, NONE, include_auth=True)
    assert selected == []
    assert prompts == [
        p for p in before if SERVICES["auth"].description.lower() not in p
    ]
    assert len(prompts) == len(SERVICES) - 1


def test_a_prompt_names_the_components_the_project_lacks(tmp_path: Path) -> None:
    says = f"  Add {SERVICES['auth'].description.lower()}"
    _, without = _asked(tmp_path, NONE)
    _, having = _asked(tmp_path, NONE, include_database=True)
    assert without[0] == f"{says} (will auto-add: database)?"
    assert having[0] == f"{says}?"
