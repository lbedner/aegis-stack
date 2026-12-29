"""Adding a plugin to a project, and taking it out again.

The in-repo plugin (``tests/fixtures/aegis_plugin_test``) ships a small
``templates/{{ project_slug }}/`` tree: two templates and two plain files. It
is added to a project that is its answers and nothing more.
"""

import shutil
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from aegis.constants import AnswerKeys
from aegis.core.file_manifest import FileManifest
from aegis.core.manual_updater import (
    SERVICES_CARD_FILE,
    ManualUpdater,
    UpdateResult,
    _safe_path_segment,
)
from aegis.core.migration_generator import ALEMBIC_PIN, DATABASE_OWN
from aegis.core.migration_spec import MigrationSpec
from aegis.core.plugins import template_resolver
from aegis.core.plugins.spec import PluginSpec
from tests._files import read_tree, write_tree

MODULE = "aegis_plugin_test"
SOURCE = Path(__file__).parents[1] / "fixtures" / MODULE / "src"
if str(SOURCE) not in sys.path:
    sys.path.insert(0, str(SOURCE))

from aegis_plugin_test.spec import get_spec  # noqa: E402

FOLDER = "app/services/test_plugin"
SERVICE, SEED = f"{FOLDER}/service.py", f"{FOLDER}/seeds/starter.json"
SHIPPED = {f"{FOLDER}/__init__.py", f"{FOLDER}/py.typed", SEED, SERVICE}
TABLE = MigrationSpec(
    service_name="test_plugin",
    description="Test plugin table",
    stamp_signature=("table", "test_plugin_thing"),
)
Steps = list[tuple[str, ...]]


@pytest.fixture
def project(make_project: Callable[..., Path]) -> Path:
    return make_project()


def _add(project: Path, spec: PluginSpec | None = None) -> UpdateResult:
    result = ManualUpdater(project).add_plugin(
        spec=spec or get_spec(), plugin_module_name=MODULE
    )
    assert result.success, result.error_message
    return result


def _remove(project: Path, spec: PluginSpec | None = None) -> UpdateResult:
    return ManualUpdater(project).remove_plugin(
        spec or get_spec(), plugin_module_name=MODULE
    )


def _installed(project: Path) -> list[str]:
    return [each["name"] for each in ManualUpdater(project).answers["_plugins"]]


def _shipped(project: Path) -> set[str]:
    return {path for path in read_tree(project) if path.startswith(FOLDER)}


@pytest.mark.usefixtures("steps")
class TestAddThenRemove:
    def test_it_comes_once_and_goes_whole(self, project: Path) -> None:
        for _ in range(2):  # added again, its entry is replaced
            _add(project)
            assert _installed(project) == ["test_plugin"]
            assert _shipped(project) == SHIPPED

        assert _remove(project).success
        assert _installed(project) == []
        assert _shipped(project) == set()

        again = _remove(project)
        assert not again.success and "not installed" in (again.error_message or "")

    def test_what_its_manifest_forgets_goes_too(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """crawl4ai's manifest left out its tests: they stayed behind,
        importing deleted modules. A file aegis's own templates also make is
        shared, and stays."""
        shared = f"{FOLDER}/py.typed"
        monkeypatch.setattr(ManualUpdater, "_aegis_template_paths", frozenset({shared}))
        listed = FileManifest(primary=[f"{FOLDER}/__init__.py"])
        spec = replace(get_spec(), files=listed)
        _add(project, spec)

        assert _remove(project, spec).success
        assert _shipped(project) == {shared}

    @pytest.mark.parametrize(
        ("card", "answers", "added", "left"),
        [
            # ``cards/__init__.py`` imports it where there is a service or a
            # plugin, and init leaves it out where there is neither (#1424).
            (None, "", True, None),
            (None, "include_blog: true\n", True, "ServicesCard"),
            ("# hand-edited\n", "include_blog: true\n", False, "# hand-edited\n"),
        ],
    )
    def test_the_services_card_is_there_while_it_is_imported(
        self,
        project: Path,
        card: str | None,
        answers: str,
        added: bool,
        left: str | None,
    ) -> None:
        path, name = project / SERVICES_CARD_FILE, str(SERVICES_CARD_FILE)
        if card:
            write_tree(project, {name: card})
        with (project / AnswerKeys.ANSWERS_FILENAME).open("a") as file:
            file.write(answers)

        assert (name in _add(project).files_modified) is added
        assert path.is_file()

        assert (name in _remove(project).files_deleted) is (left is None)
        assert path.exists() is (left is not None)
        assert left is None or left in path.read_text()


class TestItsTables:
    """A plugin that declares ``migrations`` gets what a service gets, or its
    tables never exist (``aegis add crawl4ai`` shipped a router over one)."""

    @pytest.mark.parametrize("had_alembic", [False, True])
    def test_they_are_made_as_it_is_added(
        self, project: Path, steps: Steps, had_alembic: bool
    ) -> None:
        if had_alembic:
            write_tree(project, {"alembic/env.py": "# the project's own\n"})

        _add(project, replace(get_spec(), migrations=[TABLE]))

        generated = ("migrate_gen", *DATABASE_OWN, "test_plugin")
        assert steps == [generated, ("migrate",), ("sync",)]
        env = (project / "alembic/env.py").read_text()
        assert (env == "# the project's own\n") is had_alembic

    def test_one_with_none_brings_no_alembic(self, project: Path, steps: Steps) -> None:
        _add(project)
        assert steps == [("sync",)]
        assert not (project / "alembic").exists()

    @pytest.mark.parametrize("has_alembic", [True, False])
    def test_they_are_exported_and_dropped_as_it_goes(
        self, project: Path, steps: Steps, has_alembic: bool
    ) -> None:
        """One more revision, so the chain still builds what the models say
        and a re-add restores the rows. The revisions stay, so alembic does
        too, though no answer asks for it."""
        _add(project)
        if has_alembic:
            (project / "alembic").mkdir()
        steps.clear()

        assert _remove(project).success

        retired = [("migrate_drop", "remove_test_plugin"), ("migrate",)]
        assert steps == [*retired * has_alembic, ("sync",)]
        pinned = ALEMBIC_PIN in (project / "pyproject.toml").read_text()
        assert pinned is has_alembic


class TestItsTemplates:
    def test_each_is_rendered_with_the_projects_answers(self, project: Path) -> None:
        written = ManualUpdater(project).install_plugin_template_tree(MODULE)
        assert set(written) == _shipped(project) == SHIPPED
        files = read_tree(project)
        name = 'PLUGIN_NAME = "demo-project-test-plugin"'
        assert name in files[f"{FOLDER}/__init__.py"]
        assert 'project_slug = "demo-project"' in files[SERVICE]
        assert "vendored fixture" in files[SEED]

    def test_a_plain_file_is_copied_not_rendered(
        self, project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Jinja syntax in a vendored asset is data."""
        root = template_resolver.get_plugin_template_root(MODULE)
        assert root is not None
        # A copy: written into the shared one, it raced every test walking it.
        copy = shutil.copytree(root, tmp_path / "templates")
        braces = {f"{{{{ project_slug }}}}/{FOLDER}/a.json": '{"a": "{{ kept }}"}\n'}
        write_tree(copy, braces)
        monkeypatch.setattr(
            template_resolver, "get_plugin_template_root", lambda _name: copy
        )

        ManualUpdater(project).render_plugin_tree(MODULE)

        assert read_tree(project)[f"{FOLDER}/a.json"] == '{"a": "{{ kept }}"}\n'

    @pytest.mark.parametrize("on", [False, True])
    def test_an_options_files_come_only_with_it(self, project: Path, on: bool) -> None:
        """crawl4ai's Overseer page, under ``include_htmx``: on a Flet-only
        stack it made the htmx component's own directory."""
        updater = ManualUpdater(project)
        updater.answers["include_seeds"] = on
        extras = {"include_seeds": [f"{FOLDER}/seeds"]}

        written = updater.render_plugin_tree(MODULE, extras=extras).written

        assert (
            set(written) == _shipped(project) == (SHIPPED if on else SHIPPED - {SEED})
        )

    def test_a_package_with_no_templates_writes_nothing(self, project: Path) -> None:
        updater = ManualUpdater(project)
        assert updater.install_plugin_template_tree("json") == []
        with pytest.raises(ModuleNotFoundError):
            updater.install_plugin_template_tree("aegis_stack_not_installed")


class TestAFileItReplaces:
    """Its files are its own and an upgrade renders them again. But they are
    in the user's repo, where that is not plain to see: an edit it replaces is
    kept under ``.aegis/plugin-backups/``, and named."""

    @pytest.mark.parametrize(
        ("label", "folder"), [("test_plugin/0.0.1",) * 2, (None, "previous")]
    )
    def test_an_edit_is_kept_and_named(
        self, project: Path, label: str | None, folder: str
    ) -> None:
        updater, backups = ManualUpdater(project), project / ".aegis/plugin-backups"
        updater.render_plugin_tree(MODULE)
        as_shipped = (project / SERVICE).read_text()
        assert updater.render_plugin_tree(MODULE).replaced == []
        assert not backups.exists()  # nothing changed, nothing kept

        (project / SERVICE).write_text("my local edit\n")
        result = updater.render_plugin_tree(MODULE, backup_label=label)

        assert (project / SERVICE).read_text() == as_shipped
        assert result.replaced == [SERVICE]
        assert read_tree(backups) == {f"{folder}/{SERVICE}": "my local edit\n"}

    @pytest.mark.parametrize(
        "name",
        [
            "../../etc",
            "a/b",
            "scraper/../../..",
            "..",
            ".",
            "...",
            "",
            "/",
            "..\\..\\windows",
            "1.0/rc1",
        ],
    )
    def test_no_name_or_version_leads_out_of_the_backups(self, name: str) -> None:
        """Neither is checked on install, and the answers file is the user's
        to edit."""
        root = Path("/backups")
        assert (root / _safe_path_segment(name)).resolve().parent == root

    @pytest.mark.parametrize("name", ["scraper", "metrics_hub", "1.2.0", "2.0.0-rc1"])
    def test_an_ordinary_one_is_unchanged(self, name: str) -> None:
        assert _safe_path_segment(name) == name
