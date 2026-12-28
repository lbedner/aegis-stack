"""``PluginSpec``: its defaults, the names older callers read it by, and that
every in-tree service and component is a first-party one."""

from collections.abc import Mapping

import pytest

from aegis.core.components import COMPONENTS, ComponentSpec, ComponentType
from aegis.core.file_manifest import FileManifest
from aegis.core.plugins.spec import PluginKind, PluginSpec
from aegis.core.services import SERVICES, ServiceSpec
from tests._plugins import plugin

LISTS = (
    "required_components",
    "recommended_components",
    "required_services",
    "required_plugins",
    "conflicts",
    "pyproject_deps",
    "docker_services",
    "template_files",
)


def test_defaults() -> None:
    spec, other = plugin(), plugin()
    assert (spec.type, spec.version, spec.verified) == (None, "0.0.0", True)
    assert spec.files == FileManifest()
    for name in LISTS:
        assert getattr(spec, name) == []
        assert getattr(spec, name) is not getattr(other, name)


def test_kind_is_required() -> None:
    with pytest.raises(TypeError, match="'kind'"):
        PluginSpec(name="x", description="d")  # type: ignore[call-arg]


def test_older_names_read_the_same_lists() -> None:
    spec = plugin(required_components=["redis"], recommended_components=["backend"])
    assert spec.requires is spec.required_components
    assert spec.recommends is spec.recommended_components


@pytest.mark.parametrize(
    ("registry", "cls", "kind", "type_"),
    [
        (SERVICES, ServiceSpec, PluginKind.SERVICE, type(None)),
        (COMPONENTS, ComponentSpec, PluginKind.COMPONENT, ComponentType),
    ],
    ids=["services", "components"],
)
def test_every_in_tree_part_is_first_party(
    registry: Mapping[str, PluginSpec],
    cls: type[PluginSpec],
    kind: PluginKind,
    type_: type,
) -> None:
    # Said by the class, for callers that name no kind.
    assert issubclass(cls, PluginSpec)
    assert cls(name="x", description="d").kind is kind  # type: ignore[call-arg]
    for name, spec in registry.items():
        assert type(spec) is cls, name
        assert (spec.kind, spec.verified) == (kind, True), name
        assert isinstance(spec.type, type_), name
