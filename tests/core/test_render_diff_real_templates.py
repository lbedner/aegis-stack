"""The shipped templates that say how an update may treat them."""

import pytest

from aegis.core.render_diff import FilePolicy, RenderDiffEngine
from tests.core.conftest import maximal_answers


@pytest.mark.parametrize(
    ("path", "policy"),
    [
        ("README.md", FilePolicy.USER_OWNED),
        ("mkdocs.yml", FilePolicy.USER_OWNED),
        ("docs/api.md", FilePolicy.USER_OWNED),
        ("docs/development.md", FilePolicy.USER_OWNED),
        ("docs/health.md", FilePolicy.USER_OWNED),
        ("Dockerfile", FilePolicy.WARN_IF_DIVERGED),
        ("app/services/system/health_db.py", FilePolicy.NO_BACKUP),
        ("app/services/system/health_db_sqlite.py", FilePolicy.NO_BACKUP),
        ("app/services/system/health_db_postgres.py", FilePolicy.NO_BACKUP),
        ("app/components/backend/startup/database_init.py", FilePolicy.NO_BACKUP),
        ("pyproject.toml", FilePolicy.DEFAULT),
    ],
)
def test_the_policy_is_read_and_not_shipped(
    template_engine: RenderDiffEngine, path: str, policy: FilePolicy
) -> None:
    assert template_engine.policy_for(path) == policy
    assert "{#- aegis:" not in template_engine._render(path, maximal_answers())
