"""Build the generator self-ontology directly from live registries.

Every node and edge is derived programmatically from ``COMPONENTS``,
``SERVICES``, ``BLUEPRINTS``, each spec's ``FileManifest``, and the Copier
template tree — no template path or spec name is hard-coded here.
"""

from __future__ import annotations

from pathlib import Path

from ...blueprints import BLUEPRINTS
from ..component_files import (
    JINJA_EXTENSION,
    PROJECT_SLUG_PLACEHOLDER,
    _is_tooling_file,
    get_template_path,
)
from ..components import COMPONENTS
from ..services import SERVICES
from .model import (
    SCHEMA_VERSION,
    Edge,
    EdgeKind,
    GeneratorModel,
    Kind,
    Node,
    node_id,
)


def _resolve_template_paths(template_root: Path, manifest_path: str) -> list[str]:
    """Expand a manifest file or directory entry into actual template-tree POSIX paths."""
    normalized = manifest_path.replace("\\", "/")
    candidate = template_root / normalized
    if candidate.exists() and candidate.is_dir():
        return sorted(
            file_path.relative_to(template_root).as_posix()
            for file_path in candidate.rglob("*")
            if file_path.is_file() and not _is_tooling_file(file_path)
        )
    jinja_candidate = template_root / f"{normalized}{JINJA_EXTENSION}"
    if jinja_candidate.is_file():
        return [f"{normalized}{JINJA_EXTENSION}"]
    if candidate.is_file():
        return [normalized]
    return []


def build() -> GeneratorModel:
    """Construct the generator ``GeneratorModel`` from ``COMPONENTS``, ``SERVICES``, and ``BLUEPRINTS``."""
    template_root = get_template_path() / PROJECT_SLUG_PLACEHOLDER

    nodes: dict[str, Node] = {}
    edges: set[Edge] = set()

    def add_node(node: Node) -> Node:
        nodes.setdefault(node.id, node)
        return nodes[node.id]

    specs: list[tuple[str, object, str]] = [
        *((name, spec, "component") for name, spec in COMPONENTS.items()),
        *((name, spec, "service") for name, spec in SERVICES.items()),
    ]

    for name, spec, spec_type in specs:
        spec_node = add_node(Node(kind=Kind.SPEC, name=name, spec_type=spec_type))  # type: ignore[arg-type]

        # Requirements (components + services)
        for req in getattr(spec, "required_components", ()) or ():
            edges.add(
                Edge(
                    source=spec_node.id,
                    target=node_id(Kind.SPEC, req),
                    kind=EdgeKind.REQUIRES,
                )
            )
        for req in getattr(spec, "required_services", ()) or ():
            edges.add(
                Edge(
                    source=spec_node.id,
                    target=node_id(Kind.SPEC, req),
                    kind=EdgeKind.REQUIRES,
                )
            )

        # Documentation link
        docs_path = getattr(spec, "docs_path", None)
        if docs_path:
            doc_node = add_node(Node(kind=Kind.DOC, name=docs_path))
            edges.add(
                Edge(
                    source=doc_node.id,
                    target=spec_node.id,
                    kind=EdgeKind.DOCUMENTS,
                )
            )

        # FileManifest -> produces + gated_by
        manifest = getattr(spec, "files", None)
        if manifest is None:
            continue

        for entry in manifest.primary:
            for tmpl_path in _resolve_template_paths(template_root, entry):
                tmpl_node = add_node(Node(kind=Kind.TEMPLATE, name=tmpl_path))
                edges.add(
                    Edge(
                        source=spec_node.id,
                        target=tmpl_node.id,
                        kind=EdgeKind.PRODUCES,
                    )
                )

        for gate_key, extra_entries in (manifest.extras or {}).items():
            for entry in extra_entries:
                for tmpl_path in _resolve_template_paths(template_root, entry):
                    tmpl_node = add_node(Node(kind=Kind.TEMPLATE, name=tmpl_path))
                    edges.add(
                        Edge(
                            source=spec_node.id,
                            target=tmpl_node.id,
                            kind=EdgeKind.PRODUCES,
                        )
                    )
                    edges.add(
                        Edge(
                            source=tmpl_node.id,
                            target=gate_key,
                            kind=EdgeKind.GATED_BY,
                        )
                    )

    # Blueprints: nodes with `requires` links to their parts and no produced files.
    for slug, blueprint in BLUEPRINTS.items():
        bp_name = f"blueprint/{slug}"
        bp_node = add_node(Node(kind=Kind.SPEC, name=bp_name, spec_type="blueprint"))
        for part in blueprint.contents:
            edges.add(
                Edge(
                    source=bp_node.id,
                    target=node_id(Kind.SPEC, part),
                    kind=EdgeKind.REQUIRES,
                )
            )

    sorted_nodes = tuple(sorted(nodes.values(), key=lambda n: n.id))
    sorted_edges = tuple(
        sorted(edges, key=lambda e: (e.kind.value, e.source, e.target))
    )
    return GeneratorModel(
        schema_version=SCHEMA_VERSION,
        nodes=sorted_nodes,
        edges=sorted_edges,
    )
