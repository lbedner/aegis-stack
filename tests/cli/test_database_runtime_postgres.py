"""A generated project's ``db_session`` against a real PostgreSQL.

Skipped without one on localhost:5432. Each script runs in the generated
project, in a process of its own: ``app`` is imported afresh.

Run with: pytest tests/cli/test_database_runtime_postgres.py -v -m postgres
"""

import pytest

from .conftest import POSTGRES_TEST_PASSWORD
from .test_database_runtime import ON_ANY_DATABASE, SCRIPT
from .test_utils import CLITestResult, run_project_command

# Pinned to one xdist worker: the tests share the one test database, which is
# dropped and created again.
pytestmark = [
    pytest.mark.postgres,
    pytest.mark.slow,
    pytest.mark.xdist_group("db-runtime-postgres"),
]

DATABASE_URL = (
    f"postgresql://postgres:{POSTGRES_TEST_PASSWORD}@localhost:5432/"
    "test-database-postgres-runtime"
)

GIVES_ITS_CONNECTION_BACK = """
with db_session() as session:
    session.add(Person(name="Alice"))
try:
    with db_session() as session:
        session.add(Person(name="Bob"))
        raise ValueError("on purpose")
except ValueError:
    pass
assert engine.pool.checkedout() == 0
assert stored() == [("Alice", None)]
"""

READ_BY_ANOTHER_WHILE_OPEN = """
with db_session() as first:
    first.add(Person(name="Alice"))
    first.commit()
    assert stored() == [("Alice", None)]
"""

TALKS_TO_POSTGRES = """
with db_session() as session:
    version = session.execute(text("SELECT version()")).scalar_one()
assert version.startswith("PostgreSQL")
"""


@pytest.mark.parametrize(
    "body",
    [
        *ON_ANY_DATABASE,
        pytest.param(GIVES_ITS_CONNECTION_BACK, id="gives its connection back"),
        pytest.param(READ_BY_ANOTHER_WHILE_OPEN, id="is read by another while open"),
        pytest.param(TALKS_TO_POSTGRES, id="talks to postgres"),
    ],
)
def test_db_session(
    generated_db_project_postgres: CLITestResult | None, body: str
) -> None:
    if generated_db_project_postgres is None:
        pytest.skip("PostgreSQL not available on localhost:5432")
        return  # never reached: it narrows the type
    assert generated_db_project_postgres.project_path is not None
    result = run_project_command(
        ["uv", "run", "python", "-c", SCRIPT.format(body=body)],
        generated_db_project_postgres.project_path,
        # Both: outside Docker the project reads the second.
        env_overrides={
            "DATABASE_URL": DATABASE_URL,
            "DATABASE_URL_LOCAL": DATABASE_URL,
            "VIRTUAL_ENV": "",
        },
    )
    assert result.success, result.stdout + result.stderr
