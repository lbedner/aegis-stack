"""``generate_revisions`` runs the project's own generator, in its venv."""

from collections.abc import Iterator
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from aegis.core.migration_generator import (
    MigrationGenerationError,
    ServiceMigrationSpec,
    generate_drop_revision,
    generate_plugin_migrations,
    generate_revisions,
)


@pytest.fixture(autouse=True)
def formatted() -> Iterator[Mock]:
    """The formatter shares ``subprocess``; these tests watch the generator."""
    with patch(
        "aegis.core.migration_generator.ruff_fix_files", return_value=True
    ) as ruff:
        yield ruff


def test_what_it_writes_is_formatted(tmp_path: Path, formatted: Mock) -> None:
    """A revision lands after the asking command's format pass, so the
    generator formats its own output, as init leaves every file."""
    versions = _versions(tmp_path)

    def fake_run(cmd: list[str], **_kw: object) -> Mock:
        (versions / "001_auth.py").write_text("")
        return Mock(returncode=0, stderr="", stdout="")

    with patch("aegis.core.migration_generator.subprocess.run", side_effect=fake_run):
        written = generate_revisions(tmp_path, ["auth"])

    formatted.assert_called_once_with(tmp_path, [str(p) for p in written])


def _versions(tmp_path: Path) -> Path:
    versions = tmp_path / "alembic" / "versions"
    versions.mkdir(parents=True)
    return versions


def test_runs_migrate_gen_in_the_project_venv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("UV_PYTHON", "3.11")
    versions = _versions(tmp_path)

    def fake_run(cmd: list[str], **_kw: object) -> Mock:
        (versions / "001_auth.py").write_text("")
        return Mock(returncode=0, stderr="", stdout="001_auth.py\n")

    with patch(
        "aegis.core.migration_generator.subprocess.run", side_effect=fake_run
    ) as run:
        written = generate_revisions(
            tmp_path, ["auth", "finance"], python_version="3.13"
        )

    cmd = run.call_args.args[0]
    assert cmd[:4] == ["uv", "run", "--project", str(tmp_path)]
    assert "--python" in cmd and cmd[cmd.index("--python") + 1] == "3.13"
    assert cmd[-5:] == ["python", "-m", "app.cli.migrate_gen", "auth", "finance"]
    env = run.call_args.kwargs["env"]
    assert "VIRTUAL_ENV" not in env
    # the tool's own interpreter pin must not reach the project's resolve
    assert "UV_PYTHON" not in env
    assert written == [versions / "001_auth.py"]


def test_the_drop_revision_runs_in_the_project_venv_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``aegis remove <plugin>`` retires its tables through the project's own
    ``migrate_drop``, under the same invocation ``migrate_gen`` gets."""
    monkeypatch.setenv("UV_PYTHON", "3.11")
    versions = _versions(tmp_path)

    def fake_run(cmd: list[str], **_kw: object) -> Mock:
        (versions / "004_remove_crawl4ai.py").write_text("")
        return Mock(returncode=0, stderr="", stdout="")

    with patch(
        "aegis.core.migration_generator.subprocess.run", side_effect=fake_run
    ) as run:
        written = generate_drop_revision(tmp_path, "remove_crawl4ai")

    cmd = run.call_args.args[0]
    assert cmd[:4] == ["uv", "run", "--project", str(tmp_path)]
    assert cmd[-4:] == ["python", "-m", "app.cli.migrate_drop", "remove_crawl4ai"]
    assert "UV_PYTHON" not in run.call_args.kwargs["env"]
    assert written == [versions / "004_remove_crawl4ai.py"]


@pytest.mark.parametrize("plugin", [True, False])
def test_only_a_plugins_revisions_restore_its_data(
    tmp_path: Path, plugin: bool
) -> None:
    """A re-added plugin gets back what its removal exported; a service's
    revisions never ask."""
    _versions(tmp_path)
    run = Mock(return_value=Mock(returncode=0, stderr="", stdout=""))
    spec = Mock(
        migrations=[ServiceMigrationSpec(service_name="crawler", description="Crawls")]
    )
    with patch("aegis.core.migration_generator.subprocess.run", run):
        if plugin:
            generate_plugin_migrations(tmp_path, spec)
        else:
            generate_revisions(tmp_path, ["crawler"])

    assert ("AEGIS_RESTORE_DATA" in run.call_args.kwargs["env"]) is plugin


def test_a_plugins_revisions_follow_the_database_components(tmp_path: Path) -> None:
    """A plugin's tables can point at the component's own (a key into
    ``stored_object``), so the component's revision comes first: on a
    project that predates a table of its own, the run writes it before the
    plugin's revision points at it. The audit log's comes with it: a plugin
    may be the first thing that migrates."""
    _versions(tmp_path)
    run = Mock(return_value=Mock(returncode=0, stderr="", stdout=""))
    spec = Mock(
        migrations=[ServiceMigrationSpec(service_name="crawler", description="Crawls")]
    )
    with patch("aegis.core.migration_generator.subprocess.run", run):
        generate_plugin_migrations(tmp_path, spec)

    assert run.call_args.args[0][-4:] == [
        "database",
        "database_audit",
        "database_outside",
        "crawler",
    ]


def test_a_plugins_data_runs_in_its_revision(tmp_path: Path) -> None:
    """A plugin's ``data_body`` runs first in the revision the run writes
    for it, as an in-tree service's does: the rows a new key points at."""
    versions = _versions(tmp_path)
    body = "    op.execute('INSERT INTO stored_object SELECT 1')"

    def fake_run(cmd: list[str], **_kw: object) -> Mock:
        (versions / "002_crawler.py").write_text(
            "def upgrade() -> None:\n    pass\n\n\ndef downgrade() -> None:\n    pass\n"
        )
        return Mock(returncode=0, stderr="", stdout="")

    spec = Mock(
        migrations=[
            ServiceMigrationSpec(
                service_name="crawler", description="Crawls", data_body=body
            )
        ]
    )
    with patch("aegis.core.migration_generator.subprocess.run", side_effect=fake_run):
        generate_plugin_migrations(tmp_path, spec)

    upgrade = (versions / "002_crawler.py").read_text().split("def downgrade")[0]
    assert body in upgrade


def test_returns_only_files_this_call_wrote(tmp_path: Path) -> None:
    versions = _versions(tmp_path)
    (versions / "001_auth.py").write_text("")

    def fake_run(cmd: list[str], **_kw: object) -> Mock:
        (versions / "002_blog.py").write_text("")
        return Mock(returncode=0, stderr="", stdout="")

    with patch("aegis.core.migration_generator.subprocess.run", side_effect=fake_run):
        assert generate_revisions(tmp_path, ["blog"]) == [versions / "002_blog.py"]


def test_no_services_runs_nothing(tmp_path: Path) -> None:
    with patch("aegis.core.migration_generator.subprocess.run") as run:
        assert generate_revisions(tmp_path, []) == []
    run.assert_not_called()


def test_failure_raises_with_the_generator_output(tmp_path: Path) -> None:
    _versions(tmp_path)
    with (
        patch(
            "aegis.core.migration_generator.subprocess.run",
            return_value=Mock(
                returncode=1, stderr="ImportError: no module named plaid", stdout=""
            ),
        ),
        pytest.raises(MigrationGenerationError, match="plaid"),
    ):
        generate_revisions(tmp_path, ["finance"])


def test_alembic_pin_matches_the_template(tmp_path: Path) -> None:
    """``_pin_alembic`` writes what a rendered project would have pinned."""
    from aegis.core.migration_generator import ALEMBIC_PIN

    template = Path("aegis/templates/copier-aegis-project/{{ project_slug }}")
    assert f'"{ALEMBIC_PIN}"' in (template / "pyproject.toml.jinja").read_text()


@pytest.mark.parametrize(
    ("migrations", "deps", "pins"),
    [
        ([{"service_name": "crawler"}], [], 1),
        ([], [], 0),
        # The plugin names alembic itself: that line is the pin.
        ([{"service_name": "crawler"}], ["alembic>=1.13"], 0),
    ],
)
def test_the_template_pins_alembic_for_a_plugin_with_migrations(
    migrations: list[dict[str, str]], deps: list[str], pins: int
) -> None:
    """A plugin that brings migrations needs alembic, and ``_pin_alembic``
    used to be the only thing that said so. The pin then lived outside the
    template, so every later regen read pyproject.toml as hand-edited and
    merged it (with a backup) instead of re-rendering it."""
    from jinja2 import Environment, FileSystemLoader

    from aegis.core.component_files import get_copier_defaults, get_template_path
    from aegis.core.migration_generator import ALEMBIC_PIN

    env = Environment(loader=FileSystemLoader(str(get_template_path())))
    plugin = {"name": "crawl4ai", "pyproject_deps": deps, "migrations": migrations}
    rendered = env.get_template("{{ project_slug }}/pyproject.toml.jinja").render(
        {**get_copier_defaults(), "project_slug": "demo", "_plugins": [plugin]}
    )

    assert rendered.count(ALEMBIC_PIN) == pins


def test_bootstrap_pins_alembic_once(tmp_path: Path) -> None:
    from aegis.core.migration_generator import ALEMBIC_PIN, _pin_alembic

    pyproject = tmp_path / "pyproject.toml"
    # Every database project names alembic in its poe tasks; only the
    # dependency list decides whether it is installed.
    pyproject.write_text(
        '[project]\ndependencies = [\n    "fastapi",\n]\n'
        '\n[tool.poe.tasks.migrate]\ncmd = "uv run alembic upgrade head"\n'
    )
    _pin_alembic(tmp_path)
    _pin_alembic(tmp_path)
    assert pyproject.read_text().count(ALEMBIC_PIN) == 1


def test_an_extra_before_the_pin_does_not_hide_it(tmp_path: Path) -> None:
    """The dependency list was read up to its first ``]``, which is inside
    ``uvicorn[standard]``; a pin further down went unseen and a second one
    was written at the top."""
    from aegis.core.migration_generator import ALEMBIC_PIN, _pin_alembic

    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[project]\ndependencies = [\n    "uvicorn[standard]>=0.30",\n'
        f'    "{ALEMBIC_PIN}",\n]\n'
    )
    _pin_alembic(tmp_path)
    assert pyproject.read_text().count(ALEMBIC_PIN) == 1


class TestDataStatements:
    """``ServiceMigrationSpec.data_sql`` (#1110): the one thing the models
    can never derive. ``generate_revisions`` appends it to the revision it
    wrote for the service - or, when the models produced nothing for that
    service (``finance_auth_link``: its FKs are inline in ``finance`` now),
    writes a data-only revision so the statement still has a home."""

    SENTINEL = "standalone@finance.local"

    def test_appended_to_the_revision_the_service_wrote(self, tmp_path: Path) -> None:
        versions = _versions(tmp_path)

        def fake_run(cmd: list[str], **_kw: object) -> Mock:
            (versions / "001_finance_auth_link.py").write_text(
                "from alembic import op\n\n\ndef upgrade() -> None:\n    pass\n\n\n"
                "def downgrade() -> None:\n    pass\n"
            )
            return Mock(returncode=0, stderr="", stdout="")

        with patch(
            "aegis.core.migration_generator.subprocess.run", side_effect=fake_run
        ):
            written = generate_revisions(tmp_path, ["finance_auth_link"])

        assert written == [versions / "001_finance_auth_link.py"]
        src = written[0].read_text()
        assert self.SENTINEL in src
        assert src.index(self.SENTINEL) < src.index("def downgrade")

    def test_data_only_revision_when_the_models_wrote_nothing(
        self, tmp_path: Path
    ) -> None:
        versions = _versions(tmp_path)
        (versions / "001_auth.py").write_text("")
        (versions / "002_finance.py").write_text("")

        with patch(
            "aegis.core.migration_generator.subprocess.run",
            return_value=Mock(returncode=0, stderr="", stdout=""),
        ):
            written = generate_revisions(tmp_path, ["finance_auth_link"])

        assert written == [versions / "003_finance_auth_link.py"]
        src = written[0].read_text()
        assert "revision = '003'" in src
        assert "down_revision = '002'" in src
        assert self.SENTINEL in src
        assert "def downgrade" in src

    def test_data_only_revision_is_written_once(self, tmp_path: Path) -> None:
        versions = _versions(tmp_path)
        (versions / "001_finance_auth_link.py").write_text("")

        with patch(
            "aegis.core.migration_generator.subprocess.run",
            return_value=Mock(returncode=0, stderr="", stdout=""),
        ):
            assert generate_revisions(tmp_path, ["finance_auth_link"]) == []

    def test_services_without_data_are_untouched(self, tmp_path: Path) -> None:
        versions = _versions(tmp_path)

        with patch(
            "aegis.core.migration_generator.subprocess.run",
            return_value=Mock(returncode=0, stderr="", stdout=""),
        ):
            assert generate_revisions(tmp_path, ["blog"]) == []
        assert list(versions.glob("*.py")) == []


class TestScratchReplayFailure:
    """A revision that needs data dies replaying onto the empty scratch database.

    All the operator gets today is the traceback tail, which ends in the
    migration's own message — nothing says which revision, that the database
    was a scratch one, or that the fix is to tolerate an empty database.
    """

    TRACEBACK = (
        "Traceback (most recent call last):\n"
        '  File "/app/.venv/lib/python3.13/site-packages/alembic/runtime/migration.py"'
        ", line 623, in run_migrations\n"
        "    step.migration_fn(**kw)\n"
        '  File "/app/alembic/versions/009_seed_projects.py", line 41, in upgrade\n'
        "    owner = conn.execute(select(User)).one()\n"
        "sqlalchemy.exc.NoResultFound: No row was found when one was required\n"
    )

    def _error(self, tmp_path: Path, stderr: str) -> str:
        _versions(tmp_path)
        with (
            patch(
                "aegis.core.migration_generator.subprocess.run",
                return_value=Mock(returncode=1, stderr=stderr, stdout=""),
            ),
            pytest.raises(MigrationGenerationError) as caught,
        ):
            generate_revisions(tmp_path, ["insights"])
        return str(caught.value)

    def test_names_the_revision_and_the_scratch_database(self, tmp_path: Path) -> None:
        message = self._error(tmp_path, self.TRACEBACK)
        assert "009_seed_projects.py" in message
        assert "scratch" in message
        # Last word, so it survives a tail read and is not buried in traceback.
        assert message.rstrip().endswith("empty database.")

    def test_unrelated_failure_is_left_alone(self, tmp_path: Path) -> None:
        message = self._error(tmp_path, "ImportError: no module named plaid")
        assert "plaid" in message
        assert "scratch" not in message
