"""Tests for LLM catalog CLI commands."""

import re
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from typer.testing import CliRunner

from app.cli import llm
from app.cli.main import app
from app.services.ai.domains.llm.etl.llm_sync_service import SyncResult
from app.services.ai.domains.llm.llm_service import ModalityListResult, VendorListResult
from tests._cli import invoke


@pytest.mark.parametrize(
    ("command", "says"),
    [
        ("vendors", ["List all LLM vendors"]),
        ("modalities", ["List all modalities"]),
        ("status", ["Show LLM catalog statistics"]),
        (
            "sync",
            [
                "Sync LLM catalog",
                "--mode",
                "--dry-run",
                "--refresh",
                "--source",
                "cloud",
                "local",
            ],
        ),
        ("list", ["List LLM models", "--vendor", "--modality"]),
        ("use", ["Switch to a different LLM model", "--force"]),
        ("info", ["Show detailed information"]),
        ("current", ["Show current LLM configuration"]),
    ],
)
def test_a_command_says_what_it_does_and_takes(command: str, says: list[str]) -> None:
    result = CliRunner().invoke(app, ["llm", command, "--help"])

    # Styled, ``--mode`` is two spans with a reset between the dashes.
    shown = re.sub(r"\x1b\[[0-9;]*m", "", result.output)
    assert result.exit_code == 0
    assert [text for text in says if text not in shown] == []


@pytest.mark.parametrize(
    ("command", "reads", "rows", "says"),
    [
        ("vendors", "list_vendors", [], ["No vendors found", "llm sync"]),
        (
            "vendors",
            "list_vendors",
            [
                VendorListResult(name="anthropic", model_count=22),
                VendorListResult(name="openai", model_count=15),
            ],
            ["anthropic", "22", "openai", "15", "2 total"],
        ),
        ("modalities", "list_modalities", [], ["No modalities found", "llm sync"]),
        (
            "modalities",
            "list_modalities",
            [
                ModalityListResult(modality="audio", model_count=72),
                ModalityListResult(modality="text", model_count=1748),
            ],
            ["audio", "72", "text", "1748", "2 total"],
        ),
    ],
)
def test_the_catalog_is_counted_or_said_to_be_empty(
    monkeypatch: pytest.MonkeyPatch,
    command: str,
    reads: str,
    rows: list[Any],
    says: list[str],
) -> None:
    monkeypatch.setattr(llm, reads, AsyncMock(return_value=rows))

    result = invoke(["llm", command])

    shown = " ".join(result.output.split())  # a title wraps in a narrow table
    assert result.exit_code == 0
    assert [text for text in says if text not in shown] == []


@pytest.mark.parametrize(
    ("asked", "source"),
    [
        ([], "cloud"),
        (["--source=cloud"], "cloud"),
        (["--source=all"], "all"),
        (["--source=local"], "local"),
        (["-s", "local"], "local"),
        # What the local engine's was called before there were others.
        (["--source=ollama"], "local"),
    ],
)
def test_a_sync_is_of_the_source_asked_for(
    monkeypatch: pytest.MonkeyPatch, asked: list[str], source: str
) -> None:
    sync = AsyncMock(return_value=SyncResult(vendors_added=1, models_added=2))
    monkeypatch.setattr(llm, "sync_llm_catalog", sync)
    monkeypatch.setattr(llm, "Session", MagicMock())
    monkeypatch.setattr(llm, "engine", MagicMock())

    result = invoke(["llm", "sync", *asked])

    assert result.exit_code == 0, result.output
    assert [call.kwargs["source"] for call in sync.call_args_list] == [source]


def test_list_without_filters_shows_models(monkeypatch: pytest.MonkeyPatch) -> None:
    model = MagicMock(
        display_id="alpha",
        vendor="demo",
        context_window=4096,
        input_price=None,
        output_price=None,
        released_on=None,
    )
    read = AsyncMock(return_value=[model])
    monkeypatch.setattr(llm, "list_models", read)

    result = invoke(["llm", "list"])
    assert result.exit_code == 0
    assert "alpha" in result.output
    assert "--limit" not in result.output

    result = invoke(["llm", "list", "--limit", "1"])
    assert result.exit_code == 0
    assert "--limit" not in result.output

    read.return_value = [model, MagicMock(display_id="beta")]
    result = invoke(["llm", "list", "--limit", "1"])
    assert result.exit_code == 0
    assert "alpha" in result.output
    assert "beta" not in result.output
    assert "--vendor" in result.output and "--limit" in result.output
    assert "--modality" in result.output


def test_list_empty_catalog_suggests_sync(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm, "list_models", AsyncMock(return_value=[]))
    result = invoke(["llm", "list"])
    assert result.exit_code == 0
    assert "llm sync" in result.output
