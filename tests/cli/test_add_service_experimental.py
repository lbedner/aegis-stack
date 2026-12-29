"""``aegis add-service`` says once that a service is experimental. A line, not
a prompt, so a scripted install is not interrupted."""

from pathlib import Path

import pytest

from aegis.cli import brand
from aegis.i18n import t
from tests._git import repo
from tests.cli._project import answers_only
from tests.cli.test_utils import run_aegis_command, strip_ansi_codes


@pytest.mark.parametrize(("service", "warnings"), [("finance", 1), ("blog", 0)])
def test_an_experimental_service_is_said_to_be_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, service: str, warnings: int
) -> None:
    monkeypatch.setattr("typer.confirm", lambda *_, **__: False)

    result = run_aegis_command(
        "add-service", service, "--project-path", str(repo(answers_only(tmp_path)))
    )

    assert result.success, result.stderr
    warning = t("add_service.experimental_warning", service=service)
    assert strip_ansi_codes(result.stdout).count(warning) == warnings


def test_badge_is_the_label_in_the_warning_colour() -> None:
    """The one word every list shows."""
    assert strip_ansi_codes(brand.experimental_badge()) == brand.experimental_label()
    assert brand.experimental_badge() != brand.experimental_label()
