"""What ``db_session`` does on SQLite in a generated project. Each script runs
inside the project, in a process of its own."""

import pytest

from .test_utils import CLITestResult, run_project_command

# One xdist worker, so they share the one generated_db_project (one uv sync).
pytestmark = [pytest.mark.slow, pytest.mark.xdist_group("db-runtime")]

# {body} is what one test does with the session.
SCRIPT = """
import os
os.makedirs("data", exist_ok=True)

from app.core.db import db_session, engine
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Field, SQLModel

class Person(SQLModel, table=True):
    __tablename__ = "runtime_people"
    id: int | None = Field(default=None, primary_key=True)
    name: str
    email: str | None = None
    parent_id: int | None = Field(default=None, foreign_key="runtime_people.id")

def stored() -> list[tuple[str, str | None]]:
    with db_session() as session:
        return sorted((person.name, person.email) for person in session.query(Person))

own = [Person.__table__]
SQLModel.metadata.drop_all(engine, tables=own)
SQLModel.metadata.create_all(engine, tables=own)
{body}
SQLModel.metadata.drop_all(engine, tables=own)
"""

COMMITS = """
with db_session() as session:
    session.add(Person(name="Alice", email="alice@example.com"))
    session.add_all([Person(name="Bob"), Person(name="Carol")])
assert stored() == [("Alice", "alice@example.com"), ("Bob", None), ("Carol", None)]
"""

# Rows the database already has, and one it was not sent yet.
ROLLS_BACK_ON_AN_ERROR = """
try:
    with db_session() as session:
        session.add_all([Person(name="Alice"), Person(name="Bob")])
        session.flush()
        session.add(Person(name="Carol"))
        raise ValueError("on purpose")
except ValueError:
    pass
else:
    raise AssertionError("the error was swallowed")
assert stored() == [], stored()
"""

COMMITS_ONLY_WHEN_TOLD = """
with db_session(autocommit=False) as session:
    session.add(Person(name="Alice"))
assert stored() == [], stored()
with db_session(autocommit=False) as session:
    session.add(Person(name="Bob"))
    session.commit()
assert stored() == [("Bob", None)], stored()
"""

ENFORCES_FOREIGN_KEYS = """
with db_session() as session:
    parent = Person(name="Parent")
    session.add(parent)
    session.flush()
    session.add(Person(name="Child", parent_id=parent.id))
try:
    with db_session() as session:
        session.add(Person(name="Orphan", parent_id=99999))
except IntegrityError:
    pass
else:
    raise AssertionError("a parent that is not there was taken")
assert stored() == [("Child", None), ("Parent", None)], stored()
"""

# What any database does: PostgreSQL's file runs these too.
ON_ANY_DATABASE = [
    pytest.param(COMMITS, id="commits"),
    pytest.param(ROLLS_BACK_ON_AN_ERROR, id="rolls back on an error"),
    pytest.param(COMMITS_ONLY_WHEN_TOLD, id="commits only when told"),
    pytest.param(ENFORCES_FOREIGN_KEYS, id="enforces foreign keys"),
]

# A session that is closed lets go of its rows.
CLOSES_EITHER_WAY = """
with db_session() as session:
    person = Person(name="Alice")
    session.add(person)
assert person not in session
try:
    with db_session() as session:
        person = session.query(Person).one()
        raise ValueError("on purpose")
except ValueError:
    pass
assert person not in session
"""


@pytest.mark.parametrize(
    "body", [*ON_ANY_DATABASE, pytest.param(CLOSES_EITHER_WAY, id="closes either way")]
)
def test_a_session(generated_db_project: CLITestResult, body: str) -> None:
    assert generated_db_project.project_path is not None
    result = run_project_command(
        ["uv", "run", "python", "-c", SCRIPT.format(body=body)],
        generated_db_project.project_path,
        step_name="db_session",
        timeout=60,
    )
    assert result.success, f"{result.stdout}\n{result.stderr}"
