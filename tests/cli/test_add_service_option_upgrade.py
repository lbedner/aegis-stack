"""Adding an option to an installed service leaves the project as init would.

``add-service "ai[...,voice]"`` on a project with ``ai`` set ``ai_voice`` and
copied the voice-only files, but every file it already had kept its first
render, voice off: ``speech.py`` stayed a stub, the router never mounted it,
and ``AIService`` had no ``stt``/``tts``. It also re-created files the
project had deleted, because it copied the service's whole footprint again.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from aegis.core.manual_updater import ManualUpdater
from tests._git import repo

from ._project import add_files_of, answers_only, done_on, run_on
from .conftest import ProjectFactory

AI = "app/services/ai"
SPEECH = "app/components/backend/api/ai/speech.py"
EVALS_PAGE = "app/components/web_frontend/overseer_ai_evals.py"


def test_voice_added_later_is_as_init_makes_it(
    project_factory: ProjectFactory,
) -> None:
    """In the files that were there, an edited one keeping its edit; and what
    the project deleted is not brought back."""
    project = project_factory("base_with_ai_sqlite_service")
    base = project / f"{AI}/service/base.py"
    assert "def stt" not in base.read_text()
    base.write_text(base.read_text() + "\n\n# kept by the project\n")
    deleted = project / "app/components/backend/api/ai/analytics.py"
    deleted.unlink()

    add_files_of(project, "ai", ai_voice=True)

    assert "def stt" in base.read_text()
    assert "# kept by the project" in base.read_text()
    assert "speech" in (project / "app/components/backend/api/ai/router.py").read_text()
    assert "/transcribe" in (project / SPEECH).read_text()
    assert "import speech" in (project / "app/cli/ai/__init__.py").read_text()
    assert (project / "app/cli/ai/speech.py").exists()
    assert (project / f"{AI}/domains/voice/__init__.py").exists()
    # The voice tables' package arrives with the option.
    assert (project / f"{AI}/models/voice/profile.py").exists()
    assert not deleted.exists()


def test_an_auth_level_upgrade_takes_too(project_factory: ProjectFactory) -> None:
    """Auth's level used a hand-kept list of files to overwrite, edits and
    all; it is the same option upgrade now."""
    project = project_factory("base_with_auth_service")
    user = project / "app/models/user.py"
    user.write_text(user.read_text() + "\n\n# kept by the project\n")

    add_files_of(project, "auth", auth_level="org")

    text = user.read_text()
    assert "role" in text
    assert "# kept by the project" in text
    assert (project / "app/services/auth/domains/orgs/organizations.py").exists()


def test_adding_evals_brings_the_harness(project_factory: ProjectFactory) -> None:
    project = project_factory("base_with_ai_sqlite_service")
    assert not (project / f"{AI}/domains/evals").exists()

    add_files_of(project, "ai", ai_evals=True)

    assert (project / f"{AI}/domains/evals/runner.py").exists()
    # The run's tables, and what keeps a run in them, arrive with it.
    assert (project / f"{AI}/models/evals/run.py").exists()
    assert (project / f"{AI}/domains/evals/recorder.py").exists()
    assert (project / "evals/starter.yaml").exists()
    assert "evals" in (project / "pyproject.toml").read_text()
    # And the ways to run and read it: the CLI, the API, make.
    assert "import evals" in (project / "app/cli/ai/__init__.py").read_text()
    assert (project / "app/cli/ai/evals.py").exists()
    router = (project / "app/components/backend/api/ai/router.py").read_text()
    assert "evals.router" in router
    assert "eval_runs" in (project / f"{AI}/service/__init__.py").read_text()
    assert "evals-ci:" in (project / "Makefile").read_text()
    # The Overseer's Evals section needs the htmx frontend, which this lacks.
    assert not (project / EVALS_PAGE).exists()

    add_files_of(project, "htmx")

    assert "evals_context" in (project / EVALS_PAGE).read_text()


def test_the_frontend_brings_no_evals_section_without_evals(
    project_factory: ProjectFactory,
) -> None:
    project = project_factory("base_with_ai_sqlite_service")

    add_files_of(project, "htmx")

    page = project / EVALS_PAGE
    assert not page.exists() or not page.read_text().strip()


def test_adding_evals_to_a_langchain_project_is_refused(tmp_path: Path) -> None:
    project = answers_only(tmp_path, include_ai=True, **ON_LANGCHAIN)

    result = ManualUpdater(project).add_component(
        "ai", {"ai_evals": True}, run_post_gen=False
    )

    assert not result.success
    assert "Pydantic AI" in (result.error_message or "")
    assert not (project / AI).exists()


@pytest.mark.slow
def test_a_memory_ai_moves_to_a_database(project_factory: ProjectFactory) -> None:
    """Memory holds nothing a database would lose, so ``ai[sqlite,evals]`` on
    a memory project persists it, with the database it needs, rather than
    refusing the only way off the default backend."""
    # Not the default provider: what the request does not name stays the
    # project's, rather than a fresh install's defaults riding the upgrade in.
    project = project_factory("ai_memory_openai")

    done_on(project, "add-service", "ai[sqlite,evals]")

    answers = (project / ".copier-answers.yml").read_text()
    assert "ai_backend: sqlite" in answers
    assert "include_database: true" in answers
    assert "ai_providers: openai" in answers
    assert (project / f"{AI}/models/evals/run.py").exists()
    assert (project / f"{AI}/domains/evals/runner.py").exists()


ENGINE = "app/components/inference/engine.py"
LLAMACPP = "app/components/inference/llamacpp.py"


def test_an_engine_switch_on_an_older_project_brings_the_engine(
    project_factory: ProjectFactory,
) -> None:
    """A project generated before the engine interface never had its files:
    they are not the project's deletions, so the switch to llama.cpp brings
    them. An empty module of the project's own, which no template renders,
    is left alone."""
    project = project_factory("base")
    add_files_of(project, "inference", inference_engine="ollama")
    for rel in (ENGINE, LLAMACPP):
        (project / rel).unlink()
    own = project / "app/main.py"
    own.write_text("")

    def older(updater: ManualUpdater) -> set[str]:
        return set(updater._aegis_template_paths) - {ENGINE, LLAMACPP}

    with patch.object(ManualUpdater, "_paths_at_project_commit", property(older)):
        add_files_of(project, "inference", inference_engine="llamacpp")

    assert (project / ENGINE).exists()
    assert "llama" in (project / LLAMACPP).read_text().lower()
    assert own.exists()


def test_adding_embed_server_takes_torch_out(project_factory: ProjectFactory) -> None:
    """A stack whose RAG embeds in the app's process keeps that until it
    adds ``embed_server``: then torch, its index and the raised memory
    limit go, and the default embedder is a server."""
    project = project_factory("base_with_ai_sqlite_service")
    # OpenAI among the providers: a server to embed with once it moves out.
    add_files_of(project, "ai", ai_rag=True, ai_providers="openai")
    before = (project / "pyproject.toml").read_text()
    assert "torch" in before and "sentence-transformers" in before
    assert "1536M" in (project / "docker-compose.yml").read_text()

    add_files_of(project, "ai", ai_rag_embed_server=True)

    after = (project / "pyproject.toml").read_text()
    assert "torch" not in after and "sentence-transformers" not in after
    assert "chromadb" in after
    config = (project / "app/core/config.py").read_text()
    # However the line is wrapped once formatted.
    assert re.search(r'RAG_EMBEDDING_PROVIDER: str = \(?\s*"openai"', config)
    assert "1536M" not in (project / "docker-compose.yml").read_text()


# What is refused, before the plan is shown ---------------------------------

# Its inference serves no embeddings.
NO_EMBEDDER = {
    "ai_providers": "llamacpp",
    "include_inference": True,
    "inference_engine": "llamacpp",
    "inference_embeddings": "none",
}
ON_LANGCHAIN = {"ai_framework": "langchain", "ai_backend": "sqlite"}
ON_PYDANTIC_AI = {"ai_framework": "pydantic-ai", "ai_backend": "sqlite"}


def _asked(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    services: str,
    answers: dict[str, Any],
) -> tuple[str, list[dict[str, Any]]]:
    """``add-service services`` on a project of ``answers`` alone, its updater
    stood in for: what was said, and what each add of the (first) one was
    given."""
    updater = MagicMock()
    monkeypatch.setattr("aegis.commands.add_service.ManualUpdater", updater)
    result = run_on(repo(answers_only(tmp_path, **answers)), "add-service", services)
    adds = updater.return_value.add_component.call_args_list
    asked = services.partition("[")[0]
    given = [call.args[1] for call in adds if call.args[0] == asked]
    return result.stdout + result.stderr, given


@pytest.mark.parametrize(
    ("answers", "services", "said"),
    [
        # Of an AI service it has, and of one it is adding.
        (
            {"include_ai": True, **NO_EMBEDDER},
            "ai[llamacpp,rag,embed_server]",
            "nothing to embed with",
        ),
        (
            {"include_ai": False, **NO_EMBEDDER},
            "ai[llamacpp,rag,embed_server]",
            "nothing to embed with",
        ),
        # The framework is the project's: the brackets do not name one.
        ({"include_ai": True, **ON_LANGCHAIN}, "ai[sqlite,evals]", "Pydantic AI"),
    ],
)
def test_what_the_project_cannot_do_is_refused(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    answers: dict[str, Any],
    services: str,
    said: str,
) -> None:
    output, given = _asked(tmp_path, monkeypatch, services, answers)
    assert (said in output, given) == (True, []), output


@pytest.mark.parametrize(
    ("answers", "services", "added"),
    [
        # What a removed AI left in the answers is not what a new one starts
        # from: neither its RAG nor its framework.
        (
            {"include_ai": False, "ai_rag": True, **NO_EMBEDDER},
            "ai[llamacpp]",
            [{"ai_rag": False}],
        ),
        (
            {"include_ai": False, **ON_LANGCHAIN},
            "ai[sqlite,evals]",
            [{"ai_evals": True}],
        ),
        # The backend is the project's: the brackets do not name one.
        ({"include_ai": True, **ON_PYDANTIC_AI}, "ai[evals]", [{"ai_evals": True}]),
        # It could not run its evals before this either.
        (
            {"include_ai": True, "ai_evals": True, **ON_LANGCHAIN},
            "ai[voice]",
            [{"ai_voice": True}],
        ),
        # Two of them: each is applied.
        (
            {"include_ai": True, **NO_EMBEDDER},
            "ai[embed_in_process,rag],ai[voice]",
            [{"ai_rag": True, "ai_voice": None}, {"ai_rag": None, "ai_voice": True}],
        ),
        # The providers its brackets name; both with none.
        ({}, "finance[plaid]", [{"finance_plaid": True, "finance_snaptrade": False}]),
        ({}, "finance", [{"finance_plaid": True, "finance_snaptrade": True}]),
    ],
)
def test_what_the_project_can_do_is_added(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    answers: dict[str, Any],
    services: str,
    added: list[dict[str, bool | None]],
) -> None:
    output, given = _asked(tmp_path, monkeypatch, services, answers)
    assert len(given) == len(added), output
    for options, wanted in zip(given, added, strict=True):
        assert {name: options.get(name) for name in wanted} == wanted


def test_an_option_with_tables_needs_the_database_free(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("aegis.cli.validation.stack_holds_sqlite", lambda *_: True)
    answers = {"include_ai": True, **ON_PYDANTIC_AI}
    output, given = _asked(tmp_path, monkeypatch, "ai[evals]", answers)
    assert ("make stop" in output, given) == (True, []), output
