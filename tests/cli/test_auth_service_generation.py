"""What ``auth`` brings to a generated project, and when ``init`` refuses it."""

import re
from configparser import ConfigParser
from pathlib import Path

import pytest

from aegis.core.project_deps import dependencies

from .conftest import ProjectFactory
from .test_utils import revision_chain, run_aegis_command


def test_a_project_without_a_database_has_none_of_it(
    project_factory: ProjectFactory,
) -> None:
    project = project_factory("base")
    for path in ("app/components/backend", "app/components/frontend"):
        assert (project / path).is_dir(), path
    for path in ("alembic", "app/core/db.py"):
        assert not (project / path).exists(), path


def test_auth_brings_its_files_database_and_first_revision(
    project_factory: ProjectFactory,
) -> None:
    project = project_factory("base_with_auth_service")

    for path in (
        "app/components/backend/api/auth/router.py",
        "app/core/db.py",
        "app/core/security.py",
        "app/models/user.py",
        "app/services/auth/__init__.py",
        "alembic/env.py",
        "alembic/script.py.mako",
        "tests/api/test_auth_endpoints.py",
        "tests/services/test_auth_integration.py",
    ):
        assert (project / path).is_file(), path

    declared = dependencies(project)
    for dependency in (
        "python-jose[cryptography]==3.5.0",
        "bcrypt>=4.0.0",
        "python-multipart==0.0.37",
        "sqlmodel>=0.0.14",
        "sqlalchemy>=2.0.0",
        "aiosqlite>=0.19.0",
    ):
        assert any(d.startswith(dependency) for d in declared), dependency

    config = ConfigParser()
    config.read(project / "alembic/alembic.ini")
    assert config["alembic"]["script_location"] == "alembic"
    assert config["alembic"]["prepend_sys_path"] == "."
    assert config["alembic"]["version_path_separator"] == "os"

    versions = project / "alembic/versions"
    assert revision_chain(versions)["001"] is None
    # The post-generation format, which settles the quotes, may have failed.
    revision = (versions / "001_auth.py").read_text().replace("'", '"')
    user = re.search(r'op\.create_table\(\s*"user",(.*?)\n    \)', revision, re.DOTALL)
    assert user is not None
    assert {"email", "hashed_password"} <= set(
        re.findall(r'sa\.Column\(\s*"(\w+)"', user[1])
    )
    assert "def downgrade() -> None:" in revision


@pytest.mark.parametrize(
    ("component", "needed"),
    [("redis", "database,redis"), ("worker", "database,redis,worker")],
)
def test_auth_beside_components_without_its_database_is_refused(
    tmp_path: Path, component: str, needed: str
) -> None:
    """Each way out is said: add it, or let the service bring it."""
    result = run_aegis_command(
        "init",
        "test-auth-insufficient",
        "--services",
        "auth",
        "--components",
        component,
        "--no-interactive",
        "--yes",
        "--output-dir",
        str(tmp_path),
    )

    assert result.returncode == 1
    assert [line.strip() for line in result.stderr.splitlines()] == [
        "Service-component compatibility errors:",
        "• Service 'auth' requires component 'database'",
        f"Suggestion: Add missing components --components {needed}",
        "Or remove --components to let services auto-add dependencies.",
        "Alternatively, use interactive mode to auto-add service dependencies.",
    ]
    assert not list(tmp_path.iterdir())
