"""Each part's facts the generated app reads (its category, its CLI name)
are declared once, on its PluginSpec, and written into the template as
``app/core/parts.py`` by ``make parts``. A spec changed without
regenerating the file fails here."""

import ast
from pathlib import Path

from aegis.constants import PostgresProviders, WorkerBackends
from aegis.core import parts
from aegis.core.components import COMPONENTS
from aegis.core.services import SERVICES

CORE = Path(__file__).parents[2] / "aegis/core"


def test_the_template_file_is_what_the_specs_say() -> None:
    assert parts.TEMPLATE_FILE.read_text() == parts.render(), (
        "app/core/parts.py is stale: run `make parts`"
    )


def test_every_first_party_part_says_which_concern_it_is_in() -> None:
    """Overseer groups the parts by it. One that says nothing would pass for
    the app's own, the default a plugin gets."""
    for module, specs in (("components", COMPONENTS), ("services", SERVICES)):
        tree = ast.parse((CORE / f"{module}.py").read_text())
        said = [
            {keyword.arg for keyword in node.keywords}
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and ast.unparse(node.func) in ("ComponentSpec", "ServiceSpec")
        ]
        assert len(said) == len(specs)
        assert all("category" in keywords for keywords in said)


def test_every_option_a_part_can_take_reaches_the_app() -> None:
    """What each part could be, not only what a stack is: its declared
    options, and the axes the CLI still reads its older way, from the
    constants that hold their choices."""
    options = {
        spec.name: {o.name: o for o in parts.options_of(spec)}
        for spec in (*COMPONENTS.values(), *SERVICES.values())
    }
    assert options["ai"]["backend"].choices == ["memory", "sqlite", "postgres"]
    assert options["auth"]["level"].ordered
    assert options["worker"]["backend"].choices == WorkerBackends.ALL
    assert options["database"]["provider"].choices == PostgresProviders.ALL
    assert options["database"]["engine"].answer_key == "database_engine"
    assert options["scheduler"]["backend"].default == "memory"
    # What each choice means comes from the guided setup's own strings.
    assert parts.about(options["worker"]["backend"])["taskiq"]
    assert "(" in parts.about(options["ai"]["providers"])["anthropic"]  # pricing
    rendered = parts.render()
    assert 'answer="worker_backend"' in rendered
    assert 'answer="ai_backend"' in rendered
