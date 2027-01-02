"""The README's and the docs' component and service tables are rendered
from the specs (``aegis.core.catalog_docs``), so a part added, renamed or
described anew shows everywhere at once. A hand edit inside a table's
markers, or a spec the tables do not list, fails here."""

import re
import subprocess
import sys
from pathlib import Path

import jinja2
import pytest
import yaml

from aegis.constants import STOCK_DESCRIPTION
from aegis.core import catalog_docs
from aegis.core.components import COMPONENTS
from aegis.core.services import SERVICES
from tests.core._templates import APP, PROJECT

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("path", catalog_docs.FILES)
def test_every_table_is_what_the_specs_say(path: Path) -> None:
    text = path.read_text()
    assert text == catalog_docs.rendered(text), f"{path} is stale: run `make readme`"


@pytest.mark.parametrize("path", catalog_docs.FILES)
def test_every_file_carries_a_table(path: Path) -> None:
    text = path.read_text()
    assert any(catalog_docs.start(kind) in text for kind in catalog_docs.KINDS), path


@pytest.mark.parametrize(
    ("kind", "specs"), [("components", COMPONENTS), ("services", SERVICES)]
)
def test_every_spec_has_a_row(kind: str, specs: dict) -> None:
    table = catalog_docs.table(kind)
    for spec in specs.values():
        assert f"**[{spec.display_title}]" in table, spec.name
        assert spec.description in table, spec.name


@pytest.mark.parametrize("edit", ["| a hand edit |\n", ""])
def test_what_is_in_a_table_is_written_again(edit: str) -> None:
    marked = f"{catalog_docs.start('services')}\n{edit}{catalog_docs.end('services')}"
    assert "a hand edit" not in catalog_docs.rendered(marked)
    assert catalog_docs.table("services") in catalog_docs.rendered(marked)


def test_the_dead_docs_index_is_gone() -> None:
    """``scripts/gen_docs.py`` writes the docs index from the README; a file
    on disk under that name is shadowed and never published."""
    assert not (ROOT / "docs" / "index.md").exists()


class _Untagged(yaml.SafeLoader):
    """``mkdocs.yml`` carries ``!!python/name`` tags; the nav needs none."""


_Untagged.add_multi_constructor("", lambda loader, suffix, node: None)
SPECS = {**COMPONENTS, **SERVICES}


def _nav() -> dict[str, list[str]]:
    """Each page in the docs nav, by path: the titles leading to it."""
    found: dict[str, list[str]] = {}

    def walk(items: list, trail: list[str]) -> None:
        for item in items:
            for title, value in item.items() if isinstance(item, dict) else ():
                if isinstance(value, list):
                    walk(value, [*trail, title])
                else:
                    found[value] = [*trail, title]

    walk(yaml.load((ROOT / "mkdocs.yml").read_text(), Loader=_Untagged)["nav"], [])
    return found


def _trail(spec: object) -> list[str]:
    nav = _nav()
    path = spec.docs_path  # type: ignore[attr-defined]
    page = next(p for p in (f"{path}.md", f"{path}/index.md") if p in nav)
    return nav[page]


@pytest.mark.parametrize("name", sorted(SPECS))
def test_a_parts_docs_sit_under_its_category(name: str) -> None:
    """The nav files each part's page under the section its category
    names (``PluginSpec.category``), the way Overseer groups the app."""
    spec = SPECS[name]
    section = _trail(spec)[1]
    assert section.lower() == spec.category.value, (
        f"{name}: its docs sit under {section!r}, its category is "
        f"{spec.category.value!r}: move the page in mkdocs.yml's nav"
    )


@pytest.mark.parametrize("name", sorted(SPECS))
def test_the_nav_calls_a_part_experimental_only_when_its_spec_does(name: str) -> None:
    spec = SPECS[name]
    labelled = any("(Experimental)" in title for title in _trail(spec))
    assert labelled == spec.experimental, name


def test_every_component_has_its_name_in_the_app() -> None:
    """A component the CLI calls ``redis`` the app calls ``cache``: every
    spec's app name is one ``ComponentName`` has, so each rename is said."""
    constants = (APP / "core/constants.py").read_text()
    names = constants.split("class ComponentName")[1].split("\nclass ")[0]
    known = set(re.findall(r'=\s*"([a-z_]+)"', names))
    assert {s.app_name for s in COMPONENTS.values()} <= known


def _project(tmp_path: Path, answers: dict[str, object]) -> Path:
    (tmp_path / ".copier-answers.yml").write_text(yaml.safe_dump(answers))
    (tmp_path / "README.md").write_text(
        f"# app\n\n{catalog_docs.PARTS_START}\n{catalog_docs.PARTS_END}\n\nMore.\n"
    )
    return tmp_path


def test_a_projects_readme_lists_exactly_what_it_has(tmp_path: Path) -> None:
    """Generated from the project's answers (``include_<name>``), so Redis
    shows where ``include_redis`` is on, and a part it lacks is absent."""
    answers = {"project_slug": "demo", "include_redis": True, "include_blog": True}
    project = _project(tmp_path, answers)
    catalog_docs.fill_readme(project)
    readme = (project / "README.md").read_text()
    for spec in (COMPONENTS["backend"], COMPONENTS["redis"], SERVICES["blog"]):
        assert f"**{spec.display_title}**: {spec.description}" in readme, spec.name
    assert COMPONENTS["backend"].readme.reach in readme
    assert f"**{COMPONENTS['worker'].display_title}**" not in readme
    assert "stack.md" in readme  # where each part's routes, jobs and tables are
    assert "`uv run demo blog import <path>`" in readme  # a service's first step
    assert "insights collect" not in readme
    assert readme.endswith("More.\n")


@pytest.mark.parametrize(
    ("answers", "opening"),
    [
        ({}, "An Aegis Stack application on FastAPI."),
        (
            {"include_finance": True},
            "An Aegis Stack application with the Finance service, on FastAPI.",
        ),
        (
            {
                "include_blog": True,
                "include_finance": True,
                "include_worker": True,
                "include_scheduler": True,
                "include_database": True,
                "database_engine": "postgres",
            },
            "An Aegis Stack application with the Blog and Finance services, on "
            "FastAPI with a worker, a scheduler and PostgreSQL.",
        ),
        (
            {"include_redis": True, "include_database": True},
            "An Aegis Stack application on FastAPI with SQLite and Redis.",
        ),
    ],
)
def test_a_readme_opens_with_what_the_project_has(
    tmp_path: Path, answers: dict[str, object], opening: str
) -> None:
    answers["project_description"] = STOCK_DESCRIPTION
    project = _project(tmp_path, answers)
    for _ in range(2):  # written again on every update
        catalog_docs.fill_readme(project)
        readme = (project / "README.md").read_text()
        assert f"{catalog_docs.PARTS_START}\n{opening}\n\n### Components" in readme
        assert readme.count("An Aegis Stack application") == 1


@pytest.mark.parametrize("typed", ["Books for my bakery.", STOCK_DESCRIPTION])
def test_a_readme_with_a_sentence_under_its_title_gets_no_second(
    tmp_path: Path, typed: str
) -> None:
    """One its owner typed, or the stock one an earlier version printed."""
    project = _project(tmp_path, {"project_description": typed})
    readme = project / "README.md"
    readme.write_text(readme.read_text().replace("# app\n", f"# app\n\n{typed}\n"))
    catalog_docs.fill_readme(project)
    assert readme.read_text().startswith(f"# app\n\n{typed}\n\n")
    assert "An Aegis Stack application" not in readme.read_text()


def test_the_stock_description_is_copiers_default() -> None:
    questions = yaml.safe_load((ROOT / "copier.yml").read_text())
    assert questions["project_description"]["default"] == STOCK_DESCRIPTION


@pytest.mark.parametrize("typed", ["Books for my bakery.", STOCK_DESCRIPTION])
def test_a_new_readme_prints_only_a_description_someone_typed(typed: str) -> None:
    source = (APP.parent / "README.md.jinja").read_text()
    title = jinja2.Template(source.split("## What It Is Made Of")[0]).render(
        project_name="app", project_description=typed
    )
    under = "" if typed == STOCK_DESCRIPTION else f"\n\n{typed}"
    assert title.rstrip() == f"# app{under}"


def test_a_readme_without_the_markers_is_left_alone(tmp_path: Path) -> None:
    project = _project(tmp_path, {"include_blog": True})
    (project / "README.md").write_text("# mine\n")
    catalog_docs.fill_readme(project)
    assert (project / "README.md").read_text() == "# mine\n"


def test_the_readme_is_read_as_utf8_wherever_it_is(tmp_path: Path) -> None:
    """Not in the system's own encoding: a Japanese or Chinese Windows
    cannot read the README's dashes and tree lines in its own."""
    project = _project(tmp_path, {"include_blog": True})
    fill = (
        "import warnings; from pathlib import Path;"
        "from aegis.core.catalog_docs import fill_readme;"
        "warnings.simplefilter('error', EncodingWarning);"
        f"fill_readme(Path({str(project)!r}))"
    )
    ran = subprocess.run(
        [sys.executable, "-X", "warn_default_encoding", "-c", fill],
        capture_output=True,
        text=True,
    )
    assert ran.returncode == 0, ran.stderr


def test_project_tree_uses_folders_and_their_owning_specs(tmp_path: Path) -> None:
    for folder in (
        "app/components/worker",
        "app/components/web_frontend",
        "app/services/blog",
        "app/services/journal",
        "app/services/scheduler",
        "app/models",
        "alembic",
        "scripts",
        ".hidden",
        "app/__pycache__",
        "app/services/blog/nested",
    ):
        (tmp_path / folder).mkdir(parents=True, exist_ok=True)
    (tmp_path / "app" / "file.py").touch()
    tree = catalog_docs.project_tree(tmp_path)
    assert tree.splitlines()[0] == f"{tmp_path.name}/"
    assert "worker/  # Worker" in tree
    assert "web_frontend/  # Web Frontend" in tree
    assert "blog/  # Blog" in tree
    assert "scheduler/  # Scheduler" in tree
    assert "journal/\n" in tree
    assert "models/" in tree and "alembic/" in tree and "scripts/" in tree
    assert ".hidden" not in tree and "__pycache__" not in tree
    assert "file.py" not in tree and "nested" not in tree
    assert tree.index("alembic/") < tree.index("app/") < tree.index("scripts/")


def test_readme_tree_uses_saved_slug_in_a_renamed_checkout(tmp_path: Path) -> None:
    checkout = tmp_path / "update-branch"
    checkout.mkdir()
    project = _project(checkout, {"project_slug": "my-app"})
    catalog_docs.fill_readme(project)
    readme = (project / "README.md").read_text(encoding="utf-8")
    assert "## Project Structure\n\n```\nmy-app/\n" in readme


def test_tree_is_refreshed_inside_markers_and_preserves_old_readme(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path, {"include_blog": True})
    readme = project / "README.md"
    original = readme.read_text().replace(
        "More.", "## Project Structure\n\nMy old tree.\n\nMore."
    )
    readme.write_text(original)
    blog = project / "app/services/blog"
    blog.mkdir(parents=True)
    catalog_docs.fill_readme(project)
    first = readme.read_text()
    assert "blog/  # Blog" in first
    assert first.endswith("## Project Structure\n\nMy old tree.\n\nMore.\n")
    blog.rmdir()
    (project / "app/services/journal").mkdir()
    catalog_docs.fill_readme(project)
    second = readme.read_text()
    assert "blog/  # Blog" not in second and "journal/" in second
    assert second.endswith("## Project Structure\n\nMy old tree.\n\nMore.\n")


def test_manual_updater_refreshes_tree_after_folder_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aegis.core import manual_updater

    project = _project(tmp_path, {"include_blog": True})
    blog = project / "app/services/blog"
    blog.mkdir(parents=True)
    updater = object.__new__(manual_updater.ManualUpdater)
    updater.project_path = project
    updater.answers = {}
    monkeypatch.setattr(manual_updater, "_changed_files", lambda _: [])
    monkeypatch.setattr(manual_updater, "ruff_fix_files", lambda *_: True)
    monkeypatch.setattr(
        manual_updater.subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(a, 0),
    )
    updater.run_post_generation_tasks()
    assert "blog/  # Blog" in (project / "README.md").read_text()
    blog.rmdir()
    updater.run_post_generation_tasks()
    assert "blog/  # Blog" not in (project / "README.md").read_text()


def test_tree_names_installed_external_plugin_folders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aegis.core.file_manifest import FileManifest
    from aegis.core.plugins import discovery
    from aegis.core.plugins.spec import PluginKind, PluginSpec

    project = _project(tmp_path, {"_plugins": [{"name": "journal"}]})
    (project / "app/services/journal").mkdir(parents=True)
    spec = PluginSpec(
        name="journal",
        kind=PluginKind.SERVICE,
        description="Journal",
        title="My Journal",
        files=FileManifest(primary=["app/services/journal"]),
    )
    monkeypatch.setattr(discovery, "discover_plugins", lambda: [spec])
    assert "journal/  # My Journal" in catalog_docs.project_tree(project)
    (project / ".copier-answers.yml").write_text("{}")
    assert "journal/  # My Journal" not in catalog_docs.project_tree(project)


def test_project_tree_skips_gitignored_folders(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / ".gitignore").write_text(
        "data/\nnode_modules/\nhtmlcov/\nsite/\n", encoding="utf-8"
    )
    for folder in ("app", "data", "node_modules", "htmlcov", "site"):
        (tmp_path / folder).mkdir()

    tree = catalog_docs.project_tree(tmp_path)
    assert "app/" in tree
    for ignored in ("data/", "node_modules/", "htmlcov/", "site/"):
        assert ignored not in tree


ENV_EXAMPLE_TWO_GROUPS = """\
# Example environment

# =============================================================================
# COMPONENT SETTINGS
# =============================================================================

# Database settings
DATABASE_URL=sqlite:///./data/app.db
# DATABASE_ENGINE_ECHO=false  # Set to true to log all SQL queries (debugging)

# =============================================================================
# FINANCE SERVICE CONFIGURATION
# =============================================================================

# Reporting currency for net-worth rollups (ISO-4217, lowercase).
FINANCE_DEFAULT_CURRENCY=usd
# FINANCE_RULES_LOOKBACK_DAYS=31
"""


def test_env_example_groups_read_headings_and_variables() -> None:
    """`# ====` headings name the groups; a `NAME=value` line is set, the
    commented-out `# NAME=value` lines optional, plain comments ignored."""
    groups = catalog_docs.env_example_groups(ENV_EXAMPLE_TWO_GROUPS)
    assert list(groups) == ["COMPONENT SETTINGS", "FINANCE SERVICE CONFIGURATION"]
    assert groups["COMPONENT SETTINGS"] == [
        ("DATABASE_URL", True),
        ("DATABASE_ENGINE_ECHO", False),
    ]
    assert groups["FINANCE SERVICE CONFIGURATION"] == [
        ("FINANCE_DEFAULT_CURRENCY", True),
        ("FINANCE_RULES_LOOKBACK_DAYS", False),
    ]


def test_every_env_group_name_is_a_heading_in_the_env_example() -> None:
    """A renamed heading in `.env.example.jinja` fails here, so the README's
    Configuration section cannot point at a group that no longer exists."""
    headings = set(
        catalog_docs.env_example_groups((PROJECT / ".env.example.jinja").read_text())
    )
    for spec in [*COMPONENTS.values(), *SERVICES.values()]:
        for group in spec.readme.env_groups:
            assert group in headings, (
                f"{spec.name}: {group!r} is no heading in .env.example.jinja"
            )


def test_configuration_section_covers_a_stack_with_two_groups() -> None:
    """One line per env group the selected specs name: the variables set in
    `.env.example` first, then the commented-out ones marked optional."""
    specs = [COMPONENTS["database"], SERVICES["finance"]]
    section = catalog_docs.configuration_section(
        specs, catalog_docs.env_example_groups(ENV_EXAMPLE_TWO_GROUPS)
    )
    assert (
        "- **COMPONENT SETTINGS**: set: `DATABASE_URL`; "
        "optional: `DATABASE_ENGINE_ECHO`" in section
    )
    assert (
        "- **FINANCE SERVICE CONFIGURATION**: set: `FINANCE_DEFAULT_CURRENCY`; "
        "optional: `FINANCE_RULES_LOOKBACK_DAYS`" in section
    )


def test_configuration_section_is_absent_for_a_stack_with_no_groups() -> None:
    """Blog declares no env groups, so no Configuration section prints."""
    groups = catalog_docs.env_example_groups(ENV_EXAMPLE_TWO_GROUPS)
    assert catalog_docs.configuration_section([SERVICES["blog"]], groups) == ""


def test_a_projects_readme_configuration_lists_its_env_groups(tmp_path: Path) -> None:
    """The managed block's Configuration section is read from the project's
    own `.env.example`, one line per env group of the installed specs."""
    project = _project(tmp_path, {"include_database": True, "include_finance": True})
    (project / ".env.example").write_text(ENV_EXAMPLE_TWO_GROUPS)
    catalog_docs.fill_readme(project)
    readme = (project / "README.md").read_text()
    assert (
        "- **COMPONENT SETTINGS**: set: `DATABASE_URL`; "
        "optional: `DATABASE_ENGINE_ECHO`" in readme
    )
    assert (
        "- **FINANCE SERVICE CONFIGURATION**: set: `FINANCE_DEFAULT_CURRENCY`; "
        "optional: `FINANCE_RULES_LOOKBACK_DAYS`" in readme
    )
    # The core parts' APPLICATION SETTINGS group is not in this `.env.example`:
    # left out of the section, not an error.
    assert "APPLICATION SETTINGS" not in readme


def test_no_configuration_section_when_no_group_matches(tmp_path: Path) -> None:
    """An `.env.example` without any of the specs' headings prints no
    Configuration section at all."""
    project = _project(tmp_path, {"include_finance": True})
    (project / ".env.example").write_text("# nothing here yet\n")
    catalog_docs.fill_readme(project)
    assert "### Configuration" not in (project / "README.md").read_text()
