"""
Component Dependency Validation Tests for Aegis Stack CLI.

This module tests the component dependency resolution system to ensure:
1. Hard dependencies are automatically included
2. Dependency conflicts are properly detected
3. Component specifications are correctly applied
4. Generated projects have the right dependencies

Tests the core logic in aegis.core.dependency_resolver and ensures
component combinations work as expected.
"""

import re

import pytest

from aegis.core.components import COMPONENTS, ComponentSpec, ComponentType
from aegis.core.dependency_resolver import DependencyResolver

from .conftest import ProjectFactory

# What is asked for, and what that comes to.
RESOLVED = [
    (["redis"], ["redis"]),
    (["scheduler"], ["scheduler"]),
    (["worker"], ["redis", "worker"]),
    (["worker", "scheduler"], ["redis", "worker", "scheduler"]),
    (["redis", "worker"], ["redis", "worker"]),
]


def test_component_registry_structure() -> None:
    """Test that component registry has expected structure."""
    # Verify core components exist
    component_names = set(COMPONENTS.keys())
    expected_core = {
        "redis",
        "worker",
        "scheduler",
    }  # Current infrastructure components

    assert expected_core.issubset(component_names), (
        f"Missing expected components. "
        f"Expected: {expected_core}, "
        f"Got: {component_names}"
    )

    # Verify all components have required fields
    for name, spec in COMPONENTS.items():
        assert isinstance(spec, ComponentSpec)
        assert spec.name == name
        assert isinstance(spec.type, ComponentType)
        assert isinstance(spec.description, str)
        assert len(spec.description) > 0


@pytest.mark.parametrize(
    ("asked", "added"),
    [
        (["worker"], ["redis"]),
        (["worker", "redis"], []),
        # It needs the backend too, which every project has.
        (["runner"], ["database"]),
    ],
)
def test_what_is_added_for_a_component(asked: list[str], added: list[str]) -> None:
    assert DependencyResolver.get_missing_dependencies(asked) == added


def test_worker_component_specification() -> None:
    """Test that worker component is properly specified."""
    worker_spec = COMPONENTS["worker"]

    # Worker should be infrastructure type
    assert worker_spec.type == ComponentType.INFRASTRUCTURE

    # Worker should require Redis
    requires = worker_spec.requires
    assert requires is not None and "redis" in requires

    # Worker should have arq dependency
    pyproject_deps = worker_spec.pyproject_deps
    assert pyproject_deps is not None and any("arq" in dep for dep in pyproject_deps)

    # Worker should have Docker services
    docker_services = worker_spec.docker_services
    assert docker_services is not None and any(
        "worker" in service for service in docker_services
    )

    # Worker should have template files
    template_files = worker_spec.template_files
    assert template_files is not None and any(
        "worker" in file for file in template_files
    )


def test_scheduler_component_specification() -> None:
    """Test that scheduler component is properly specified."""
    scheduler_spec = COMPONENTS["scheduler"]

    # Scheduler should be infrastructure type
    assert scheduler_spec.type == ComponentType.INFRASTRUCTURE

    # Scheduler should not require other components
    requires = scheduler_spec.requires
    assert requires is not None and not requires

    # Scheduler should have APScheduler dependency
    pyproject_deps = scheduler_spec.pyproject_deps
    assert pyproject_deps is not None and any(
        "apscheduler" in dep for dep in pyproject_deps
    )


def test_redis_component_specification() -> None:
    """Test that Redis component is properly specified."""
    redis_spec = COMPONENTS["redis"]

    # Redis should be infrastructure type
    assert redis_spec.type == ComponentType.INFRASTRUCTURE

    # Redis should not require other components (it's a base dependency)
    requires = redis_spec.requires
    assert requires is not None and not requires

    # Redis should have redis dependency
    pyproject_deps = redis_spec.pyproject_deps
    assert pyproject_deps is not None and any("redis" in dep for dep in pyproject_deps)


@pytest.mark.parametrize(("asked", "resolved"), RESOLVED)
def test_dependency_resolution(asked: list[str], resolved: list[str]) -> None:
    assert set(DependencyResolver.resolve_dependencies(asked)) == set(resolved)


def test_dependency_resolution_order() -> None:
    """Test that dependencies are resolved in correct order."""
    resolver = DependencyResolver()

    resolved = resolver.resolve_dependencies(["worker", "scheduler"])

    redis_index = resolved.index("redis")
    worker_index = resolved.index("worker")

    assert redis_index < worker_index, "Redis should come before worker"


def test_circular_dependency_detection() -> None:
    """Test that circular dependencies are detected (if any exist)."""
    # Current components don't have circular dependencies, but test the logic
    resolver = DependencyResolver()

    # This should work without infinite recursion
    resolved = resolver.resolve_dependencies(["worker", "scheduler", "redis"])

    # Should not have duplicates
    assert len(resolved) == len(set(resolved)), (
        "Resolved dependencies contain duplicates"
    )


def test_invalid_component_handling() -> None:
    """Test handling of invalid component names."""
    resolver = DependencyResolver()

    # Should raise appropriate error for invalid component
    with pytest.raises((KeyError, ValueError)):
        resolver.resolve_dependencies(["invalid_component"])


@pytest.mark.parametrize(("asked", "resolved"), RESOLVED)
def test_generated_project_has_what_each_component_needs(
    project_factory: ProjectFactory, asked: list[str], resolved: list[str]
) -> None:
    project = project_factory(components=asked)
    pyproject = (project / "pyproject.toml").read_text()
    compose = (project / "docker-compose.yml").read_text()
    for spec in (COMPONENTS[name] for name in resolved):
        for dep in spec.pyproject_deps:
            package = re.split(r">=|==|\[", dep)[0]
            assert re.search(rf"[\"']{re.escape(package)}", pyproject), dep
        for service in spec.docker_services:
            assert f"{service}:" in compose, service


def test_dependency_resolver_edge_cases() -> None:
    """Test edge cases in dependency resolution."""
    resolver = DependencyResolver()

    # Empty list should work
    resolved = resolver.resolve_dependencies([])
    assert resolved == []

    # Single component should work
    resolved = resolver.resolve_dependencies(["redis"])
    assert resolved == ["redis"]

    # Duplicate components should be deduplicated
    resolved = resolver.resolve_dependencies(["redis", "redis"])
    assert resolved == ["redis"]


def test_component_metadata_consistency() -> None:
    """Test that component metadata is consistent."""
    for name, spec in COMPONENTS.items():
        # All required dependencies should exist in registry
        requires = spec.requires
        if requires is not None:
            for required_component in requires:
                assert required_component in COMPONENTS, (
                    f"Component '{name}' requires '{required_component}' "
                    f"which is not in the component registry"
                )

        # Component name should match registry key
        assert spec.name == name

        # All lists should be initialized (not None)
        assert spec.requires is not None
        assert spec.pyproject_deps is not None
        assert spec.docker_services is not None
        assert spec.template_files is not None


def test_infrastructure_component_types() -> None:
    """Test that infrastructure components are properly categorized."""
    infrastructure_components = {
        name: spec
        for name, spec in COMPONENTS.items()
        if spec.type == ComponentType.INFRASTRUCTURE
    }

    # Should include our expected infrastructure components
    expected_infra = {"redis", "worker", "scheduler", "database"}
    actual_infra = set(infrastructure_components.keys())

    assert expected_infra.issubset(actual_infra), (
        f"Missing expected infrastructure components. "
        f"Expected: {expected_infra}, "
        f"Got: {actual_infra}"
    )


def test_dependency_resolution_performance() -> None:
    """Test that dependency resolution is performant."""
    import time

    resolver = DependencyResolver()

    # Should resolve complex dependencies quickly
    start_time = time.time()

    for _ in range(100):
        resolver.resolve_dependencies(["worker", "scheduler"])

    duration = time.time() - start_time

    # Should complete 100 resolutions in under 1 second
    assert duration < 1.0, (
        f"Dependency resolution too slow: {duration:.3f}s for 100 iterations"
    )


def test_interactive_selection_registry_sync() -> None:
    """Test that interactive selection includes every optional component."""
    from aegis.cli.interactive import get_interactive_infrastructure_components

    # Get components from registry
    infra_components = get_interactive_infrastructure_components()
    infra_names = {comp.name for comp in infra_components}

    # Every non-CORE component (infrastructure or frontend) is selectable
    registry_infra_names = {
        name for name, spec in COMPONENTS.items() if spec.type != ComponentType.CORE
    }

    # Interactive selection should include all optional components
    assert infra_names == registry_infra_names, (
        f"Interactive selection components ({infra_names}) don't match "
        f"registry optional components ({registry_infra_names}). "
        f"Missing from interactive: {registry_infra_names - infra_names}, "
        f"Extra in interactive: {infra_names - registry_infra_names}"
    )

    # Should include database component (our recent addition)
    assert "database" in infra_names, (
        "Database component should be available in interactive selection"
    )

    # Should include all expected components
    expected_components = {"redis", "worker", "scheduler", "database"}
    assert expected_components.issubset(infra_names), (
        f"Missing expected components from interactive selection. "
        f"Expected: {expected_components}, Got: {infra_names}"
    )


def test_interactive_selection_component_ordering() -> None:
    """Test that interactive selection returns components in consistent order."""
    from aegis.cli.interactive import get_interactive_infrastructure_components

    # Get components multiple times
    components1 = get_interactive_infrastructure_components()
    components2 = get_interactive_infrastructure_components()

    # Should be identical (same order)
    names1 = [comp.name for comp in components1]
    names2 = [comp.name for comp in components2]

    assert names1 == names2, f"Component ordering not consistent: {names1} vs {names2}"

    # Should be sorted alphabetically
    sorted_names = sorted(names1)
    assert names1 == sorted_names, (
        f"Components not in alphabetical order: {names1}, expected: {sorted_names}"
    )
