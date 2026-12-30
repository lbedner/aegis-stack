"""A comma inside brackets does not split a list of parts:
``inference[ollama,docker]`` is one of them, wherever a list is taken."""

from pathlib import Path
from typing import Any

import pytest

from aegis.cli.validation import parse_comma_separated_list
from tests._git import repo
from tests.cli._project import answers_only, changes_asked, done_on
from tests.cli.conftest import GenerationCalls
from tests.cli.test_utils import run_aegis_command


def test_a_comma_inside_brackets_does_not_split_the_item() -> None:
    assert parse_comma_separated_list(
        "inference[ollama,docker],worker[taskiq]", "component"
    ) == ["inference[ollama,docker]", "worker[taskiq]"]


@pytest.mark.parametrize(
    ("flag", "value", "answers"),
    [
        (
            "--components",
            "inference[ollama,docker],worker[taskiq]",
            {
                "inference_placement": "docker",
                "inference_engine": "ollama",
                "worker_backend": "taskiq",
            },
        ),
        # The provider it has anyway, spelled out.
        (
            "--services",
            "payment[stripe]",
            {"include_payment": "yes", "payment_provider": "stripe"},
        ),
        ("--services", "payment[paypal]", None),
    ],
)
def test_init_takes_the_options_a_part_has(
    init_without_generation: GenerationCalls,
    tmp_path: Path,
    flag: str,
    value: str,
    answers: dict[str, str] | None,
) -> None:
    where = ["--output-dir", str(tmp_path), "--no-interactive", "--yes"]
    result = run_aegis_command("init", "an-app", flag, value, *where)

    assert result.success is (answers is not None), result.stderr
    if answers is None:
        assert "stripe" in result.stderr + result.stdout
        assert init_without_generation == []
        return
    [(generation, _)] = init_without_generation
    context = generation.get_template_context()
    assert {name: context[name] for name in answers} == answers


@pytest.mark.parametrize(
    ("there", "command", "parts"),
    [
        (
            [],
            ["add", "ai[sqlite,evals]"],
            {"database": {}, "ai": {"ai_backend": "sqlite", "ai_evals": True}},
        ),
        (
            [],
            ["add", "scheduler", "--backend", "memory"],
            {"scheduler": {"scheduler_backend": "memory"}},
        ),
        # What it requires is not added twice.
        (["redis"], ["add", "worker[taskiq]"], {"worker": {}}),
        (["ai"], ["remove", "ai[sqlite,evals]"], {"ai": {}}),
        (["ai"], ["remove-service", "ai[sqlite,evals]"], {"ai": {}}),
        (["worker", "redis"], ["remove", "worker[arq]"], {"worker": {}, "redis": {}}),
    ],
)
def test_add_and_remove_take_a_part_with_its_options(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    there: list[str],
    command: list[str],
    parts: dict[str, dict[str, Any]],
) -> None:
    project = repo(
        answers_only(tmp_path, **{f"include_{name}": True for name in there})
    )
    asked = changes_asked(monkeypatch)
    done_on(project, *command)
    assert [name for name, _ in asked] == list(parts)
    for (_, given), answers in zip(asked, parts.values(), strict=True):
        assert {name: given[name] for name in answers} == answers
