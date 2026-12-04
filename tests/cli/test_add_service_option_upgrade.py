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
from unittest.mock import patch

import pytest

from aegis.core.manual_updater import ManualUpdater

from .conftest import ProjectFactory
from .test_utils import run_aegis_command

AI = "app/services/ai"
SPEECH = "app/components/backend/api/ai/speech.py"
EVALS_PAGE = "app/components/web_frontend/overseer_ai_evals.py"


def _add_voice(project: Path) -> None:
    result = ManualUpdater(project).add_component(
        "ai", {"ai_voice": True}, run_post_gen=False
    )
    assert result.success, result.error_message


def test_existing_files_take_the_new_option(project_factory: ProjectFactory) -> None:
    project = project_factory("base_with_ai_sqlite_service")
    assert "def stt" not in (project / f"{AI}/service/base.py").read_text()

    _add_voice(project)

    assert "def stt" in (project / f"{AI}/service/base.py").read_text()
    assert "speech" in (project / "app/components/backend/api/ai/router.py").read_text()
    assert "/transcribe" in (project / SPEECH).read_text()
    assert (project / f"{AI}/domains/voice/__init__.py").exists()
    # The voice tables' package arrives with the option.
    assert (project / f"{AI}/models/voice/profile.py").exists()


def test_an_edited_file_keeps_its_edit(project_factory: ProjectFactory) -> None:
    project = project_factory("base_with_ai_sqlite_service")
    base = project / f"{AI}/service/base.py"
    base.write_text(base.read_text() + "\n\n# kept by the project\n")

    _add_voice(project)

    text = base.read_text()
    assert "# kept by the project" in text
    assert "def stt" in text


def test_a_file_the_project_deleted_stays_deleted(
    project_factory: ProjectFactory,
) -> None:
    project = project_factory("base_with_ai_sqlite_service")
    deleted = project / "app/components/backend/api/ai/analytics.py"
    deleted.unlink()

    _add_voice(project)

    assert not deleted.exists()


def test_an_auth_level_upgrade_takes_too(project_factory: ProjectFactory) -> None:
    """Auth's level used a hand-kept list of files to overwrite, edits and
    all; it is the same option upgrade now."""
    project = project_factory("base_with_auth_service")
    user = project / "app/models/user.py"
    user.write_text(user.read_text() + "\n\n# kept by the project\n")

    result = ManualUpdater(project).add_component(
        "auth", {"auth_level": "org"}, run_post_gen=False
    )

    assert result.success, result.error_message
    text = user.read_text()
    assert "role" in text
    assert "# kept by the project" in text
    assert (project / "app/services/auth/domains/orgs/organizations.py").exists()


def test_adding_evals_brings_the_harness(project_factory: ProjectFactory) -> None:
    project = project_factory("base_with_ai_sqlite_service")
    assert not (project / f"{AI}/domains/evals").exists()

    result = ManualUpdater(project).add_component(
        "ai", {"ai_evals": True}, run_post_gen=False
    )

    assert result.success, result.error_message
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

    added = ManualUpdater(project).add_component("htmx", None, run_post_gen=False)

    assert added.success, added.error_message
    assert "evals_context" in (project / EVALS_PAGE).read_text()


def test_the_frontend_brings_no_evals_section_without_evals(
    project_factory: ProjectFactory,
) -> None:
    project = project_factory("base_with_ai_sqlite_service")

    result = ManualUpdater(project).add_component("htmx", None, run_post_gen=False)

    assert result.success, result.error_message
    page = project / EVALS_PAGE
    assert not page.exists() or not page.read_text().strip()


def test_adding_evals_to_a_langchain_project_is_refused(
    project_factory: ProjectFactory,
) -> None:
    project = project_factory("ai_langchain")

    result = ManualUpdater(project).add_component(
        "ai", {"ai_evals": True}, run_post_gen=False
    )

    assert not result.success
    assert "Pydantic AI" in (result.error_message or "")
    assert not (project / f"{AI}/domains/evals").exists()


@pytest.mark.slow
def test_a_memory_ai_moves_to_a_database(project_factory: ProjectFactory) -> None:
    """Memory holds nothing a database would lose, so ``ai[sqlite,evals]`` on
    a memory project persists it, with the database it needs, rather than
    refusing the only way off the default backend."""
    # Not the default provider: what the request does not name stays the
    # project's, rather than a fresh install's defaults riding the upgrade in.
    project = project_factory("ai_memory_openai")

    result = run_aegis_command(
        "add-service", "ai[sqlite,evals]", "--project-path", str(project), "--yes"
    )

    assert result.success, result.stderr + result.stdout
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
    project = project_factory(components=["inference[ollama]"])
    for rel in (ENGINE, LLAMACPP):
        (project / rel).unlink()
    own = project / "app/main.py"
    own.write_text("")

    def older(updater: ManualUpdater) -> set[str]:
        return set(updater._aegis_template_paths) - {ENGINE, LLAMACPP}

    with patch.object(ManualUpdater, "_paths_at_project_commit", property(older)):
        result = ManualUpdater(project).add_component(
            "inference", {"inference_engine": "llamacpp"}, run_post_gen=False
        )

    assert result.success, result.error_message
    assert (project / ENGINE).exists()
    assert "llama" in (project / LLAMACPP).read_text().lower()
    assert own.exists()


def test_adding_embed_server_takes_torch_out(project_factory: ProjectFactory) -> None:
    """A stack whose RAG embeds in the app's process keeps that until it
    adds ``embed_server``: then torch, its index and the raised memory
    limit go, and the default embedder is a server."""
    project = project_factory("base_with_ai_sqlite_service")
    updater = ManualUpdater(project)
    # OpenAI among the providers: a server to embed with once it moves out.
    added = updater.add_component(
        "ai", {"ai_rag": True, "ai_providers": "openai"}, run_post_gen=False
    )
    assert added.success, added.error_message
    before = (project / "pyproject.toml").read_text()
    assert "torch" in before and "sentence-transformers" in before
    assert "1536M" in (project / "docker-compose.yml").read_text()

    result = ManualUpdater(project).add_component(
        "ai", {"ai_rag_embed_server": True}, run_post_gen=False
    )

    assert result.success, result.error_message
    after = (project / "pyproject.toml").read_text()
    assert "torch" not in after and "sentence-transformers" not in after
    assert "chromadb" in after
    config = (project / "app/core/config.py").read_text()
    # However the line is wrapped once formatted.
    assert re.search(r'RAG_EMBEDDING_PROVIDER: str = \(?\s*"openai"', config)
    assert "1536M" not in (project / "docker-compose.yml").read_text()


STRANDING = """\
project_name: Demo
project_slug: demo
include_ai: {has_ai}
ai_providers: llamacpp
ai_rag: {rag}
ai_rag_embed_server: {rag}
include_inference: true
inference_engine: llamacpp
inference_embeddings: none
_commit: None
_src_path: aegis/templates/copier-aegis-project
"""


def _asked(tmp_path: Path, answers: str, services: str) -> tuple[str, list[dict]]:
    """``add-service services`` on a project of ``answers`` alone, its
    updater stood in for: what was said, and what each ``ai`` add was
    given."""
    import subprocess

    import typer
    from typer.testing import CliRunner

    from aegis.commands.add_service import add_service_command

    (tmp_path / ".copier-answers.yml").write_text(answers)
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run(["git", "init", "--quiet"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run([*git, "commit", "-qm", "init"], cwd=tmp_path, check=True)
    app = typer.Typer()
    app.command(name="add-service")(add_service_command)

    with patch("aegis.commands.add_service.ManualUpdater") as updater:
        result = CliRunner().invoke(
            app, [services, "--project-path", str(tmp_path), "--yes"]
        )
    adds = updater.return_value.add_component.call_args_list
    return result.output, [c.args[1] for c in adds if c.args[0] == "ai"]


@pytest.mark.parametrize("has_ai", ["true", "false"])
def test_rag_with_nothing_to_embed_is_refused_before_the_plan(
    tmp_path: Path, has_ai: str
) -> None:
    """The project's own inference stays as it is, so a RAG it cannot
    embed for is said before anything is agreed to (``ai_delta``), of an
    AI service it has and of one it is adding."""
    said, added = _asked(
        tmp_path,
        STRANDING.format(has_ai=has_ai, rag="false"),
        "ai[llamacpp,rag,embed_server]",
    )

    assert "nothing to embed with" in said
    assert added == []


def test_what_a_removed_ai_left_on_refuses_nothing(tmp_path: Path) -> None:
    """A new AI service starts from what a removal resets, which is what
    it is checked against."""
    said, added = _asked(
        tmp_path, STRANDING.format(has_ai="false", rag="true"), "ai[llamacpp]"
    )

    assert "nothing to embed with" not in said
    assert [(a["ai_rag"], a["ai_rag_embed_server"]) for a in added] == [(False, False)]


def test_each_of_two_upgrades_is_applied(tmp_path: Path) -> None:
    _said, added = _asked(
        tmp_path,
        STRANDING.format(has_ai="true", rag="false"),
        "ai[embed_in_process,rag],ai[voice]",
    )

    assert [a.get("ai_rag") for a in added] == [True, None]
    assert [a.get("ai_voice") for a in added] == [None, True]


EVALS = """\
project_name: Demo
project_slug: demo
include_ai: {has_ai}
ai_framework: {framework}
ai_backend: sqlite
ai_with_persistence: true
ai_evals: {evals}
_commit: None
_src_path: aegis/templates/copier-aegis-project
"""


def _evals_project(
    framework: str = "pydantic-ai", has_ai: str = "true", evals: str = "false"
) -> str:
    return EVALS.format(framework=framework, has_ai=has_ai, evals=evals)


def test_evals_are_checked_against_the_project_they_join(tmp_path: Path) -> None:
    """The brackets name no backend, and the project has one."""
    said, added = _asked(tmp_path, _evals_project(), "ai[evals]")

    assert [a.get("ai_evals") for a in added] == [True], said


def test_evals_the_project_cannot_run_are_refused_before_the_plan(
    tmp_path: Path,
) -> None:
    """The brackets name no framework, and the project's is LangChain."""
    said, added = _asked(tmp_path, _evals_project("langchain"), "ai[sqlite,evals]")

    assert "Pydantic AI" in said
    assert added == []


def test_a_removed_ai_services_framework_refuses_no_evals(tmp_path: Path) -> None:
    """A new AI service is the framework its brackets name, not the one a
    removed service left in the answers."""
    said, added = _asked(
        tmp_path, _evals_project("langchain", has_ai="false"), "ai[sqlite,evals]"
    )

    assert [a.get("ai_evals") for a in added] == [True], said


def test_evals_a_project_already_cannot_run_refuse_nothing_else(
    tmp_path: Path,
) -> None:
    """Only a request that makes it so is refused."""
    said, added = _asked(
        tmp_path, _evals_project("langchain", evals="true"), "ai[voice]"
    )

    assert [a.get("ai_voice") for a in added] == [True], said


def test_evals_on_a_database_the_stack_holds_are_refused(tmp_path: Path) -> None:
    """The backend is the project's, which the brackets do not name."""
    with patch("aegis.commands.add_service.stack_holds_sqlite", return_value=True):
        _said, added = _asked(tmp_path, _evals_project(), "ai[evals]")

    assert added == []
