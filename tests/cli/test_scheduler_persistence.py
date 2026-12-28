"""A scheduler keeps its jobs in a database only where that was asked for: a
database chosen for something else leaves it in memory."""

from typing import Any

import pytest

from aegis.core.template_generator import TemplateGenerator

PARTS = ("scheduler", "database")


@pytest.mark.parametrize(
    ("components", "chosen", "backend"),
    [
        (["scheduler", "database[sqlite]"], {"scheduler_backend": "sqlite"}, "sqlite"),
        (["scheduler", "database[sqlite]"], {"scheduler_backend": "memory"}, "memory"),
        (["scheduler", "database[sqlite]"], {}, "memory"),
        (["scheduler"], {}, "memory"),
        (["database[sqlite]"], {}, "memory"),
    ],
)
def test_what_the_templates_are_told(
    components: list[str], chosen: dict[str, Any], backend: str
) -> None:
    told = TemplateGenerator("demo", components, **chosen).get_template_context()
    has = {
        name: "yes" if any(name in c for c in components) else "no" for name in PARTS
    }
    assert {name: told[f"include_{name}"] for name in PARTS} == has
    assert (told["scheduler_backend"], told["database_engine"]) == (backend, "sqlite")
