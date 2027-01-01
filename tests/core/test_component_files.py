"""Tests for component file expansion, focused on skipping non-template files."""

from __future__ import annotations

from pathlib import Path

import pytest

from aegis.core import component_files
from aegis.core.component_files import (
    PROJECT_SLUG_PLACEHOLDER,
    _is_tooling_file,
    dependent_files,
    get_component_files,
    get_copier_defaults,
    get_installed_owned_paths,
    get_template_path,
    is_binary_asset,
)
from aegis.core.components import COMPONENTS
from aegis.core.services import SERVICES
from tests.core.conftest import minimal_answers


class TestIsToolingFile:
    """The walk must ignore tooling-cache dirs and compiled files."""

    def test_skips_pycache_dir(self) -> None:
        assert _is_tooling_file(
            Path("app/components/worker/__pycache__/broker.cpython-313.pyc")
        )

    def test_skips_compiled_python_anywhere(self) -> None:
        assert _is_tooling_file(Path("a/b/module.pyc"))
        assert _is_tooling_file(Path("module.pyo"))

    def test_keeps_binary_assets(self) -> None:
        assert not _is_tooling_file(Path("assets/logo.png"))
        assert is_binary_asset(Path("assets/font.WOFF2"))
        assert not is_binary_asset("app/core/config.py.jinja")

    def test_keeps_authored_python_and_jinja(self) -> None:
        assert not _is_tooling_file(Path("app/components/worker/broker.py"))
        assert not _is_tooling_file(Path("app/core/config.py.jinja"))
        assert not _is_tooling_file(Path("app/components/worker/__init__.py"))


class TestGetComponentFilesKeepsBinaryAssets:
    """An image is part of its component: it arrives with an add and goes
    with a remove, though nothing renders it."""

    def test_htmx_brings_its_images(self) -> None:
        files = get_component_files("htmx")

        assert "app/components/web_frontend/static/favicon.png" in files


class TestGetComponentFilesSkipsStrayArtefacts:
    """Regression: a stray ``.pyc`` in the template tree must not be returned.

    Importing a template's raw ``.py`` files compiles bytecode into a
    ``__pycache__`` beside them; the file walk used to include that ``.pyc``
    and the downstream UTF-8 renderer crashed reading it.
    """

    def test_pycache_excluded_from_worker_component(self) -> None:
        worker_dir = (
            get_template_path() / PROJECT_SLUG_PLACEHOLDER / "app/components/worker"
        )
        pycache = worker_dir / "__pycache__"
        stray = pycache / "broker_dramatiq.cpython-313.pyc"
        created_dir = not pycache.exists()
        pycache.mkdir(exist_ok=True)
        # Invalid UTF-8 byte that previously crashed the read_text() walk.
        stray.write_bytes(b"\xf3\x00\x01compiled")
        try:
            files = get_component_files("worker")
        finally:
            stray.unlink(missing_ok=True)
            if created_dir and pycache.exists() and not any(pycache.iterdir()):
                pycache.rmdir()

        assert not any("__pycache__" in f for f in files)
        assert not any(f.endswith(".pyc") for f in files)
        # Sanity: the real worker sources are still discovered.
        assert any(f.endswith("heartbeat.py") for f in files)


class TestAnotherSpecsGatedFilesAreNotYours:
    """Adding htmx to a project without auth must not write auth pages.

    The htmx component owns the whole ``web_frontend`` tree, and the auth
    service owns the login pages inside it - declared in auth's
    ``include_htmx`` extras bucket precisely so an htmx-without-auth
    project does not carry them. ``aegis init`` honours that; ``aegis add
    htmx`` copied the tree wholesale, leaving nine dead files nothing
    routes to.
    """

    AUTH_PAGES = "app/components/web_frontend/templates/pages/auth"
    AUTH_MACROS = "app/components/web_frontend/templates/components/auth_macros.html"

    def test_adding_htmx_without_auth_skips_the_auth_pages(self) -> None:
        files = get_component_files(
            "htmx", answers={"include_htmx": True, "include_auth": False}
        )

        assert not [f for f in files if f.startswith(self.AUTH_PAGES)]
        assert self.AUTH_MACROS not in files

    def test_adding_htmx_with_auth_keeps_them(self) -> None:
        files = get_component_files(
            "htmx", answers={"include_htmx": True, "include_auth": True}
        )

        assert [f for f in files if f.startswith(self.AUTH_PAGES)]

    def test_the_rest_of_the_frontend_comes_either_way(self) -> None:
        """Only the auth-owned subset is conditional."""
        without = get_component_files(
            "htmx", answers={"include_htmx": True, "include_auth": False}
        )

        assert [f for f in without if "web_frontend" in f]


class TestFilesListedUnderTwoGatesNeedBoth:
    """A file in two answer-keyed extras groups is gated on *both*.

    Deploy's off-site copy sits under its ``include_database`` bucket and
    its ``include_scheduler`` bucket — "listed under both, so it goes when
    either does" (``components.py``). ``aegis add database`` into a deploy
    stack honoured only the first: it copied ``offsite.py`` and
    ``drill.py`` into a stack with no scheduler, where ``backup.py``
    renders empty, so ``app/services/system`` could not import (aegis
    issue #1873).
    """

    OFFSITE = "app/services/system/offsite.py"

    def test_dependent_files_needs_every_gate(self) -> None:
        """Adding the database must not bring the scheduler's files."""
        answers = {"include_deploy": True, "include_database": True}

        files = dependent_files("database", answers, expand=True)

        assert not [f for f in files if f.endswith("offsite.py")]
        assert not [f for f in files if f.endswith("test_offsite_backup.py")]

    def test_dependent_files_with_both_gates_keeps_it(self) -> None:
        """With a scheduler too, the off-site copy is the database's neighbour."""
        answers = {
            "include_deploy": True,
            "include_database": True,
            "include_scheduler": True,
        }

        files = dependent_files("database", answers, expand=True)

        assert self.OFFSITE in files

    def test_an_option_is_a_gate_too(self) -> None:
        """An option of the owner counts: ai's voice partials sit under
        ``include_htmx`` and ``ai_voice``, so adding htmx to an AI stack
        without voice brings none of them (their imports need voice)."""
        answers = {"include_ai": True, "include_htmx": True, "ai_voice": False}

        files = dependent_files("htmx", answers, expand=True)

        assert not [f for f in files if f.endswith("chat_voices.py")]

    @pytest.mark.parametrize("name", sorted({**COMPONENTS, **SERVICES}))
    def test_adding_a_part_brings_only_what_its_owners_have(self, name: str) -> None:
        """A page of an option that is off (voice's dialog, the evals') sits
        in a folder listed whole; init leaves it out, and so does this."""
        answers = minimal_answers(*COMPONENTS, *SERVICES)
        added = set(dependent_files(name, answers, expand=True))
        assert added <= get_installed_owned_paths(answers)


def test_the_defaults_are_the_questions_own(monkeypatch: pytest.MonkeyPatch) -> None:
    """What an update fills a project's missing answers with: none of
    copier's settings, nor a default worked out from another answer."""
    config = {
        "_exclude": {"default": "x"},
        "_version": "1",
        "include_redis": {"type": "bool", "default": False},
        "ollama_mode": {"type": "str", "default": "none"},
        "project_slug": {"type": "str", "default": "{{ project_name }}"},
        "asked": {"type": "str"},
    }
    monkeypatch.setattr(component_files, "load_copier_config", lambda: config)

    assert get_copier_defaults() == {"include_redis": False, "ollama_mode": "none"}
