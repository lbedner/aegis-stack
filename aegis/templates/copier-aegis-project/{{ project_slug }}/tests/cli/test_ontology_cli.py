"""``ontology``: the app's system model in the formats other tools read
(``export``), and what a coding agent asks before it plans (``find``,
``node``, ``paths``, ``route``): the MCP ``ontology`` tool's answers, the
app's routes in them, printed alone, as a program reads them."""

import json
from typing import Any

import pytest
import yaml

from app.core.ontology import system as ontology_system
from app.services.system import health
from tests._cli import alone, invoke, printed


@pytest.fixture(autouse=True)
def _a_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    """The process a command starts as: nothing registered to check, so a
    part's live health is not read, and no model kept, for the next test
    either."""
    monkeypatch.setattr(health, "_health_checks", {})
    monkeypatch.setattr(health, "_service_health_checks", {})
    monkeypatch.setattr(ontology_system, "_kept", None)


def _found(*args: str) -> dict[str, Any]:
    return json.loads(printed("ontology", *args))


@pytest.mark.parametrize(
    ("args", "starts"), [(("export",), "#"), (("find", "--kind", "component"), "{")]
)
def test_the_real_command_prints_nothing_but_the_answer(
    args: tuple[str, ...], starts: str
) -> None:
    """Building the app logs, and none of it may reach what a program
    reads."""
    said = alone("ontology", *args)
    assert said.startswith(starts) and "backend" in said


def test_the_stack_page_lists_the_parts_and_counts_their_routes() -> None:
    """Built with the app, so its routes are in it, as a docs build has."""
    page = printed("ontology", "export")
    rows = [row.split("|") for row in page.splitlines() if row.startswith("| `")]
    assert "`backend`" in page
    assert sum(int(row[4]) for row in rows) > 0


def test_the_catalog_has_the_stack_as_its_system() -> None:
    entities = list(
        yaml.safe_load_all(printed("ontology", "export", "--format", "backstage"))
    )
    assert entities[0]["kind"] == "System"
    assert any(e["kind"] == "Component" for e in entities)


def test_otel_names_the_process_asked_for() -> None:
    attributes = _found("export", "--format", "otel", "--unit", "worker")
    assert attributes["service.name"] == "worker"


def test_find_lists_the_parts_of_a_kind_and_node_says_what_each_is_wired_to() -> None:
    ids = [n["id"] for n in _found("find", "--kind", "component")["nodes"][:2]]
    one, several = _found("node", ids[0]), _found("node", *ids)
    assert "component:backend" in printed("ontology", "find", "--kind", "component")
    assert one["node"]["id"] == ids[0]
    assert "edges" in one and "neighbors" in one
    assert [n["node"]["id"] for n in several["answers"]] == ids


def test_paths_run_from_one_part_to_another() -> None:
    """The webserver to a part it is wired to, by name."""
    edge = next(
        e
        for e in _found("node", "component:backend")["edges"]
        if e["source"] == "component:backend"
    )
    paths = _found("paths", "component:backend", edge["target"])["paths"]
    assert paths
    assert all(edge["target"] in json.dumps(path) for path in paths)


def test_a_route_walks_its_code_path() -> None:
    """Read with the app, as a shell has no running backend."""
    route = _found("find", "--kind", "route")["nodes"][0]["name"]
    assert "error" not in _found("route", route)


@pytest.mark.parametrize(
    ("args", "named"),
    [
        (("export", "--format", "c4"), "c4"),
        (("node", "component:nope"), "component:nope"),
    ],
)
def test_what_it_does_not_know_is_refused_by_name(
    args: tuple[str, ...], named: str
) -> None:
    result = invoke(["ontology", *args])
    assert result.exit_code != 0
    assert named in result.stderr + result.output
