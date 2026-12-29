"""The async URL converter in ``app/core/db.py`` must accept a SQLite URL
whatever engine the project chose.

The generated test suite points ``DATABASE_URL`` at a throwaway SQLite file
at import time, before ``app.core.db`` builds its engines, so the suite of
a Postgres project runs on SQLite like every other. A converter that only
knows ``postgresql://`` hands ``create_async_engine`` a sync ``sqlite://``
URL and the whole suite fails to collect. The CI matrix never generates a
Postgres project (it would need a server), so nothing else catches this.
"""

import ast
from typing import Any

import pytest

from tests.core._compose import render


@pytest.mark.parametrize(
    ("engine", "url", "asynchronous"),
    [
        ("sqlite", "sqlite:////tmp/app.db", "sqlite+aiosqlite:////tmp/app.db"),
        ("postgres", "sqlite:////tmp/app.db", "sqlite+aiosqlite:////tmp/app.db"),
        ("postgres", "postgresql://u:p@h/db", "postgresql+asyncpg://u:p@h/db"),
    ],
)
def test_a_url_gets_its_async_driver(engine: str, url: str, asynchronous: str) -> None:
    source = render(
        "app/core/db.py.jinja", include_database=True, database_engine=engine
    )
    [convert] = [
        node
        for node in ast.parse(source).body
        if isinstance(node, ast.FunctionDef) and node.name == "_get_async_database_url"
    ]
    names: dict[str, Any] = {}
    exec(compile(ast.Module([convert], []), "db.py", "exec"), names)  # noqa: S102
    assert names["_get_async_database_url"](url) == asynchronous
