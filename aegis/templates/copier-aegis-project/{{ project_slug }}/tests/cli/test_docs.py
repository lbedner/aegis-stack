"""Tests for CLI docs command."""

from collections.abc import Callable
from pathlib import Path

import pytest

from app.cli import docs
from app.cli.docs import (
    AEGIS_BASE,
    COMPONENT_DOCS,
    SERVICE_DOCS,
    _detect_installed,
    _format_docs_section,
)
from tests._cli import invoke


def test_every_entry_has_a_guide_a_description_and_a_whole_url() -> None:
    assert AEGIS_BASE == "https://docs.aegis-stack.io"
    assert {"backend", "frontend"} <= set(COMPONENT_DOCS)
    for name, (guide, external, description) in (COMPONENT_DOCS | SERVICE_DOCS).items():
        assert guide.startswith("/"), name
        assert description, name
        assert external is None or external.startswith("https://"), name


@pytest.mark.parametrize(
    ("there", "components", "services"),
    [
        (["services/"], [], []),
        (["components/scheduler/", "components/worker/"], ["scheduler", "worker"], []),
        (["models/__init__.py"], [], []),
        (["models/__init__.py", "models/user.py"], ["database"], []),
        (["services/auth/", "services/ai/", "services/other/"], [], ["auth", "ai"]),
    ],
)
def test_what_is_installed_is_read_off_the_folders(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    there: list[str],
    components: list[str],
    services: list[str],
) -> None:
    """The backend and frontend always are; a service without docs is not said."""
    monkeypatch.setattr(docs, "_get_app_path", lambda: tmp_path)
    for path in there:
        folder = tmp_path / path
        (folder if path.endswith("/") else folder.parent).mkdir(
            parents=True, exist_ok=True
        )
        if not path.endswith("/"):
            folder.touch()
    assert _detect_installed() == (["backend", "frontend", *components], services)


def test_a_section_names_each_item_with_its_guide_and_its_own_docs() -> None:
    lines = _format_docs_section(
        "Components", ["backend", "unknown_component", "frontend"], COMPONENT_DOCS
    )
    assert "Components:" in lines[0]
    said = "\n".join(lines)
    assert "unknown_component" not in said
    for name in ("backend", "frontend"):
        guide, external, _ = COMPONENT_DOCS[name]
        assert name in said
        assert f"Guide: {AEGIS_BASE}{guide}" in said
        assert external is not None and f"Docs:  {external}" in said


Said = Callable[[list[str], list[str]], str]


@pytest.fixture
def said(monkeypatch: pytest.MonkeyPatch) -> Said:
    """What ``docs`` prints with these components and services installed."""

    def run(components: list[str], services: list[str]) -> str:
        monkeypatch.setattr(docs, "_detect_installed", lambda: (components, services))
        result = invoke(["docs"])
        assert result.exit_code == 0, result.output
        return result.output

    return run


def test_docs_shows_what_is_installed_with_its_urls(said: Said) -> None:
    output = said(["backend", "frontend", "scheduler"], ["auth", "ai"])
    parts = ("backend", "frontend", "scheduler", "auth", "ai")
    for shown in ("Documentation", *parts, AEGIS_BASE, "fastapi.tiangolo.com"):
        assert shown in output


def test_docs_with_nothing_installed_says_so(said: Said) -> None:
    assert "No components or services detected" in said([], [])
