"""``aegis services``, and what ``aegis init --services`` decides to build."""

import re
from pathlib import Path
from unittest import mock

import pytest

from aegis.cli.callbacks import validate_and_resolve_services
from aegis.cli.interactive import interactive_project_selection
from aegis.constants import ComponentNames
from aegis.core.selection import split_services
from aegis.core.services import SERVICES
from aegis.i18n import t
from tests.cli.conftest import GenerationCalls, ProjectFactory
from tests.cli.test_utils import (
    asked_services,
    run_aegis_command,
    run_aegis_init,
    strip_ansi_codes,
)


@pytest.fixture(autouse=True)
def built(init_without_generation: GenerationCalls) -> GenerationCalls:
    """What each init asked to generate; none of it is generated here."""
    return init_without_generation


def _listed(output: str, title: str) -> list[str]:
    """The bullets init prints under ``title``."""
    section = strip_ansi_codes(output).split(f"{title}\n")[1].split("\n\n")[0]
    return [line.strip(" •") for line in section.splitlines()]


# aegis services ----------------------------------------------------------


def test_services_are_listed_with_what_they_need() -> None:
    result = run_aegis_command("services")

    assert result.returncode == 0
    lines = strip_ansi_codes(result.stdout).splitlines()
    assert lines[1:6] == [
        "AVAILABLE SERVICES",
        "=" * 40,
        "",
        "App Services",
        "-" * 40,
    ]
    # Its line ends with the description: only an experimental one is marked.
    auth = lines.index(f"  auth         - {SERVICES['auth'].description}")
    assert lines[auth + 1].strip() == "Requires components: backend, database"
    [finance] = [line for line in lines if line.startswith("  finance ")]
    assert finance.endswith(" experimental")
    assert "Use 'aegis init PROJECT_NAME --services auth' to add services" in lines


def test_no_services_to_list() -> None:
    with mock.patch("aegis.commands.services.menu", return_value={"services": []}):
        result = run_aegis_command("services")

    assert result.returncode == 0
    assert t("services.none_available") in result.stdout.splitlines()


@pytest.mark.parametrize(
    ("command", "said"),
    [
        (["services", "--help"], "List available services and their dependencies."),
        (["--help"], "services List available services and their dependencies."),
        (
            ["init", "--help"],
            f"--services -s <str> Services: {', '.join(sorted(SERVICES))}. ",
        ),
    ],
)
def test_help_names_services(command: list[str], said: str) -> None:
    result = run_aegis_command(*command)

    assert result.returncode == 0
    assert said in re.sub(r"[\s│]+", " ", strip_ansi_codes(result.stdout))


# aegis init --services ---------------------------------------------------

WITH_AUTH = ["Infrastructure: database", "Services: auth"]


@pytest.mark.parametrize(
    ("services", "components", "shown", "added", "taken"),
    [
        (["auth"], None, WITH_AUTH, ["database"], ["auth"]),
        ([" auth "], None, WITH_AUTH, ["database"], ["auth"]),
        (["auth,"], None, WITH_AUTH, ["database"], ["auth"]),
        (["auth"], ["database"], WITH_AUTH, ["database"], ["auth"]),
        (
            ["auth"],
            ["database", "worker"],
            ["Infrastructure: database, redis, worker", "Services: auth"],
            ["database", "redis", "worker"],
            ["auth"],
        ),
        (
            ["auth", "comms"],
            None,
            ["Infrastructure: database", "Services: auth, comms"],
            ["database"],
            ["auth", "comms"],
        ),
        ([""], None, [], [], []),
        (None, ["database"], ["Infrastructure: database"], ["database"], []),
    ],
)
def test_services_bring_their_components(
    services: list[str] | None,
    components: list[str] | None,
    shown: list[str],
    added: list[str],
    taken: list[str],
    built: GenerationCalls,
    tmp_path: Path,
) -> None:
    result = run_aegis_init("demo", components, tmp_path, services=services)

    assert result.returncode == 0
    lines = [line.strip() for line in strip_ansi_codes(result.stdout).splitlines()]
    summary = ("Infrastructure:", "Services:")
    assert [line for line in lines if line.startswith(summary)] == shown
    needs = "Services require components: backend, database"
    assert (needs in lines) == ("auth" in taken)
    [(asked, output_dir)] = built
    assert output_dir == tmp_path
    assert asked.project_name == "demo"
    assert asked.components == ["backend", "frontend", *added]
    assert asked.selected_services == taken


@pytest.mark.parametrize(
    ("asked", "unknown"),
    [("invalid-service", "invalid-service"), ("auth,,invalid", "invalid")],
)
def test_an_unknown_service_is_refused(
    asked: str, unknown: str, built: GenerationCalls, tmp_path: Path
) -> None:
    result = run_aegis_init("demo", output_dir=tmp_path, services=[asked])

    assert result.returncode == 1
    assert strip_ansi_codes(result.stderr).splitlines()[:2] == [
        f"Unknown services: {unknown}",
        f"Available services: {', '.join(SERVICES)}",
    ]
    assert built == []


@pytest.mark.parametrize(
    ("components", "enough"),
    [
        (["redis"], "database,redis"),
        (["worker"], "database,redis,worker"),
        (["worker", "scheduler"], "database,redis,scheduler,worker"),
    ],
)
def test_components_without_what_a_service_needs_are_refused(
    components: list[str], enough: str, built: GenerationCalls, tmp_path: Path
) -> None:
    result = run_aegis_init("demo", components, tmp_path, services=["auth"])

    assert result.returncode == 1
    assert strip_ansi_codes(result.stderr).splitlines()[:4] == [
        "Service-component compatibility errors:",
        "   • Service 'auth' requires component 'database'",
        f"Suggestion: Add missing components --components {enough}",
        "   Or remove --components to let services auto-add dependencies.",
    ]
    assert built == []


def test_naming_services_asks_nothing(built: GenerationCalls, tmp_path: Path) -> None:
    with mock.patch("typer.confirm", side_effect=AssertionError("asked")):
        result = run_aegis_init(
            "demo", output_dir=tmp_path, services=["auth"], interactive=True
        )

    assert result.returncode == 0
    assert "Component Selection" not in result.stdout
    assert len(built) == 1


def test_force_replaces_the_directory(tmp_path: Path) -> None:
    project = tmp_path / "demo"
    project.mkdir()

    result = run_aegis_init("demo", output_dir=tmp_path, services=["auth"], force=True)

    assert result.returncode == 0
    assert f"Overwriting existing directory: {project}" in result.stdout
    assert not project.exists()


@pytest.mark.parametrize(
    ("service", "wanted", "unwanted"),
    [
        (
            "auth",
            {
                "python-jose[cryptography]",
                "bcrypt",
                "sqlmodel",
                "sqlalchemy",
                "aiosqlite",
            },
            # A core dependency: auth does not own it.
            "python-multipart",
        ),
        ("ai", {"pydantic-ai-slim[openai]"}, "langchain"),
        ("ai[langchain]", {"langchain-core", "langchain-openai"}, "pydantic-ai"),
    ],
)
def test_a_services_dependencies_are_shown(
    service: str, wanted: set[str], unwanted: str, tmp_path: Path
) -> None:
    result = run_aegis_init("demo", output_dir=tmp_path, services=[service])

    assert result.returncode == 0
    listed = _listed(result.stdout, "Dependencies to be installed:")
    names = {re.split("[=<>]", dependency)[0] for dependency in listed}
    assert wanted <= names
    assert not [name for name in names if name.startswith(unwanted)]


def test_ai_options_are_said_back(tmp_path: Path) -> None:
    result = run_aegis_init("demo", output_dir=tmp_path, services=["ai[langchain]"])

    said = "AI service: framework=langchain, backend=memory, providers=public"
    assert said in result.stdout.splitlines()


def test_auth_brings_its_files_and_migrations(
    project_factory: ProjectFactory, tmp_path: Path
) -> None:
    result = run_aegis_init("demo", output_dir=tmp_path, services=["auth"])
    files = ["app/models/user.py", "app/core/security.py", "app/core/db.py"]
    auth_api = "app/components/backend/api/auth/"
    assert {*files, auth_api} <= set(_listed(result.stdout, "Component Files:"))

    project = project_factory("base_with_auth_service")
    for path in [*files, "alembic/alembic.ini", "alembic/versions/001_auth.py"]:
        assert (project / path).is_file(), path


def test_a_database_alone_has_no_migrations(project_factory: ProjectFactory) -> None:
    project = project_factory("base_with_database")

    assert (project / "app/core/db.py").is_file()
    assert not (project / "alembic").exists()


# What the prompts and the option make of an answer -----------------------


def test_auth_is_taken_from_the_prompts() -> None:
    wanted = asked_services().index("auth")
    answers = [False] * (len(ComponentNames.INFRASTRUCTURE_ORDER) + len(SERVICES))
    # Yes to auth, and to the database it needs.
    answers[len(ComponentNames.INFRASTRUCTURE_ORDER) + wanted] = True
    answers.insert(len(ComponentNames.INFRASTRUCTURE_ORDER) + wanted + 1, True)
    with (
        mock.patch("typer.confirm", side_effect=answers),
        mock.patch("aegis.cli.interactive.questionary.select") as select,
    ):
        select.return_value.ask.return_value = "basic"
        chosen = interactive_project_selection()

    assert chosen == ([], "memory", ["auth[basic]"], False)


@pytest.mark.parametrize("value", [None, ""])
def test_no_services_asked_for_is_none(value: str | None) -> None:
    assert (
        validate_and_resolve_services(mock.MagicMock(), mock.MagicMock(), value) is None
    )


@pytest.mark.parametrize(
    ("value", "services"),
    [
        ("ai[langchain, sqlite],auth", ["ai[langchain, sqlite]", "auth"]),
        ("ai[langchain],scheduler[sqlite]", ["ai[langchain]", "scheduler[sqlite]"]),
        ("ai[],auth", ["ai[]", "auth"]),
        ("ai[[test]],auth", ["ai[[test]]", "auth"]),
        # A bracket that opens nothing is a character of the name.
        ("ai],auth", ["ai]", "auth"]),
    ],
)
def test_only_commas_outside_brackets_split(value: str, services: list[str]) -> None:
    assert split_services(value) == services
