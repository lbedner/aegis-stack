"""Typed, immutable schema for the generator self-ontology.

Mirrors the generated app's ``app/core/ontology/model.py`` conventions:
frozen Pydantic models that refuse unknown fields, a ``SCHEMA_VERSION``
constant, and deterministic ``<kind>:<name>`` node identifiers.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, computed_field

from ..component_files import JINJA_EXTENSION

SCHEMA_VERSION = 1


class Kind(StrEnum):
    """Node kinds in the generator self-ontology."""

    SPEC = "spec"
    TEMPLATE = "template"
    DOC = "doc"


class EdgeKind(StrEnum):
    """Directed relationship kinds between generator nodes."""

    PRODUCES = "produces"
    GATED_BY = "gated_by"
    REQUIRES = "requires"
    DOCUMENTS = "documents"


def node_id(kind: Kind, name: str) -> str:
    """Return the canonical ``<kind>:<name>`` identifier for a node."""
    return f"{kind.value}:{name}"


class Node(BaseModel):
    """A single entity in the generator model (spec, template, or doc)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Kind
    name: str
    spec_type: Literal["component", "service", "blueprint"] | None = None

    @computed_field
    @property
    def id(self) -> str:
        return node_id(self.kind, self.name)


class Edge(BaseModel):
    """A directed link between two nodes (or a template and an answer key)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    source: str
    target: str
    kind: EdgeKind


def _normalize_spec_id(spec: str) -> str:
    prefix = f"{Kind.SPEC.value}:"
    return spec if spec.startswith(prefix) else node_id(Kind.SPEC, spec)


def _normalize_template_path(path: str) -> str:
    prefix = f"{Kind.TEMPLATE.value}:"
    cleaned = path.removeprefix(prefix).replace("\\", "/")
    return cleaned


class GeneratorModel(BaseModel):
    """Complete read-only graph of generator specs, templates, and docs."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: int = SCHEMA_VERSION
    nodes: tuple[Node, ...] = ()
    edges: tuple[Edge, ...] = ()

    def produced_by(self, spec: str) -> tuple[str, ...]:
        """Return sorted template paths produced by ``spec``."""
        src = _normalize_spec_id(spec)
        prefix = f"{Kind.TEMPLATE.value}:"
        return tuple(
            sorted(
                edge.target.removeprefix(prefix)
                for edge in self.edges
                if edge.kind is EdgeKind.PRODUCES and edge.source == src
            )
        )

    def producer_of(self, path: str) -> tuple[str, ...]:
        """Return sorted spec names that produce ``path`` (with or without ``.jinja``).

        Returns an empty tuple for any file no spec owns.
        """
        normalized = _normalize_template_path(path)
        candidates = {
            node_id(Kind.TEMPLATE, normalized),
            node_id(Kind.TEMPLATE, normalized.removesuffix(JINJA_EXTENSION)),
            node_id(Kind.TEMPLATE, f"{normalized}{JINJA_EXTENSION}"),
        }
        spec_prefix = f"{Kind.SPEC.value}:"
        return tuple(
            sorted(
                {
                    edge.source.removeprefix(spec_prefix)
                    for edge in self.edges
                    if edge.kind is EdgeKind.PRODUCES and edge.target in candidates
                }
            )
        )
