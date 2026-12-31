"""Tests for the generator self-ontology (aegis.core.self_ontology)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from aegis.blueprints import BLUEPRINTS
from aegis.core.component_files import (
    JINJA_EXTENSION,
    PROJECT_SLUG_PLACEHOLDER,
    get_component_files,
    get_template_path,
)
from aegis.core.components import COMPONENTS
from aegis.core.self_ontology import (
    SCHEMA_VERSION,
    Edge,
    EdgeKind,
    GeneratorModel,
    Kind,
    Node,
    build,
    node_id,
)
from aegis.core.services import SERVICES


def _template_root():
    return get_template_path() / PROJECT_SLUG_PLACEHOLDER


def _exists_in_template(project_rel: str) -> bool:
    root = _template_root()
    posix = project_rel.replace("\\", "/")
    return (root / posix).is_file() or (root / f"{posix}{JINJA_EXTENSION}").is_file()


def test_models_are_frozen_and_forbid_unknown_fields() -> None:
    node = Node(kind=Kind.SPEC, name="scheduler", spec_type="component")
    assert node.id == "spec:scheduler"
    assert node_id(Kind.TEMPLATE, "app/entrypoints/scheduler.py.jinja") == (
        "template:app/entrypoints/scheduler.py.jinja"
    )

    with pytest.raises(ValidationError):
        Node(kind=Kind.SPEC, name="scheduler", extra_field="nope")  # type: ignore[call-arg]

    with pytest.raises(ValidationError):
        node.name = "other"  # type: ignore[misc]

    with pytest.raises(ValidationError):
        Edge(
            source="spec:scheduler",
            target="template:x",
            kind=EdgeKind.PRODUCES,
            unknown=True,  # type: ignore[call-arg]
        )

    with pytest.raises(ValidationError):
        GeneratorModel(unknown_key=123)  # type: ignore[call-arg]


def test_build_has_schema_version_and_scheduler_matches_manifest() -> None:
    model = build()
    assert model.schema_version == SCHEMA_VERSION

    produced = model.produced_by("scheduler")
    stripped = sorted(p.removesuffix(JINJA_EXTENSION) for p in produced)
    expected = sorted(
        p.replace("\\", "/") for p in get_component_files("scheduler", full=True)
    )
    assert stripped == expected
    assert "app/entrypoints/scheduler.py.jinja" in produced


def test_every_claimed_template_file_exists() -> None:
    model = build()
    root = _template_root()
    template_nodes = [n for n in model.nodes if n.kind is Kind.TEMPLATE]
    assert template_nodes
    missing = [n.name for n in template_nodes if not (root / n.name).is_file()]
    assert missing == []


def test_every_spec_files_match_get_component_files_full() -> None:
    model = build()
    for name in (*COMPONENTS, *SERVICES):
        produced_stripped = sorted(
            p.removesuffix(JINJA_EXTENSION) for p in model.produced_by(name)
        )
        expected_existing = sorted(
            {
                p.replace("\\", "/")
                for p in get_component_files(name, full=True)
                if _exists_in_template(p)
            }
        )
        assert produced_stripped == expected_existing, f"mismatch for spec {name!r}"


def test_produced_by_and_producer_of_round_trip_and_unowned_file() -> None:
    model = build()
    assert "scheduler" in model.producer_of("app/entrypoints/scheduler.py.jinja")
    assert "scheduler" in model.producer_of("app/entrypoints/scheduler.py")
    assert model.producer_of("README.md") == ()
    assert model.producer_of("does/not/exist.py") == ()


def test_gated_by_requires_and_documents_edges() -> None:
    model = build()

    # Extras files carry gated_by edges naming the answer key.
    gated_targets = {e.target for e in model.edges if e.kind is EdgeKind.GATED_BY}
    assert "scheduler_persistence" in gated_targets
    assert "include_htmx" in gated_targets

    # Required components emit requires edges.
    auth_reqs = {
        e.target
        for e in model.edges
        if e.kind is EdgeKind.REQUIRES and e.source == node_id(Kind.SPEC, "auth")
    }
    assert node_id(Kind.SPEC, "database") in auth_reqs

    # docs_path emits documents edges.
    scheduler_docs = {
        e.source
        for e in model.edges
        if e.kind is EdgeKind.DOCUMENTS and e.target == node_id(Kind.SPEC, "scheduler")
    }
    assert node_id(Kind.DOC, "components/scheduler") in scheduler_docs


def test_blueprints_require_their_parts_and_produce_nothing() -> None:
    model = build()
    assert BLUEPRINTS
    for slug, bp in BLUEPRINTS.items():
        bp_name = f"blueprint/{slug}"
        bp_id = node_id(Kind.SPEC, bp_name)
        assert any(n.id == bp_id and n.spec_type == "blueprint" for n in model.nodes)
        assert model.produced_by(bp_name) == ()
        reqs = {
            e.target
            for e in model.edges
            if e.kind is EdgeKind.REQUIRES and e.source == bp_id
        }
        assert reqs == {node_id(Kind.SPEC, part) for part in bp.contents}
