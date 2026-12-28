"""What services need: the components they bring, and which selections are
refused."""

import re
from unittest import mock

import pytest

from aegis.core.service_resolver import ServiceResolver
from aegis.core.services import SERVICES, ServiceSpec


@pytest.mark.parametrize(
    ("services", "components"),
    [
        ([], []),
        (["auth"], ["backend", "database"]),
        (["blog"], ["backend", "database"]),
        (["insights"], ["backend", "database", "scheduler"]),
        # What both need comes once.
        (["insights", "auth"], ["backend", "database", "scheduler"]),
        (["blog", "auth"], ["backend", "database"]),
        # Only a backend that keeps rows brings the database.
        (["ai"], ["backend"]),
        (["ai[memory]"], ["backend"]),
        (["ai[sqlite]"], ["backend", "database[sqlite]"]),
    ],
)
def test_the_components_services_bring(
    services: list[str], components: list[str]
) -> None:
    resolve = ServiceResolver.resolve_service_dependencies
    assert resolve(services) == (components, components)
    compatible = ServiceResolver.validate_service_component_compatibility
    assert compatible(services, components) == []


def test_an_unknown_service_brings_nothing() -> None:
    unknown = ["unknown_service"]
    with pytest.raises(
        ValueError, match="^Invalid services: Unknown service: unknown_service$"
    ):
        ServiceResolver.resolve_service_dependencies(unknown)
    assert ServiceResolver.get_missing_components_for_services(unknown, []) == []
    assert ServiceResolver.get_service_component_summary(unknown) == {
        "unknown_service": []
    }


ORG_ONLY = r"requires 'auth\[org\]'.*Found auth level: '{}'"


@pytest.mark.parametrize(
    ("services", "why"),
    [
        (["unknown_service"], "^Unknown service: unknown_service$"),
        (["ai[invalid]"], "^Invalid ai service syntax: Unknown value 'invalid'"),
        (
            ["insights[github,invalid]"],
            "^Invalid insights service syntax: Unknown value 'invalid'",
        ),
        (["ai[evals]"], r"^ai\[evals\] needs a database"),
        # Its tables point at ``organization``, which only auth[org] ships.
        (["insights[per_user]"], r"insights\[per_user\]' requires service 'auth'"),
        (["auth[basic]", "insights[per_user]"], ORG_ONLY.format("basic")),
        (["auth[rbac]", "insights[per_user]"], ORG_ONLY.format("rbac")),
        (["auth", "insights[per_user]"], ORG_ONLY.format("basic")),
    ],
)
def test_a_selection_that_is_refused(services: list[str], why: str) -> None:
    [error] = ServiceResolver.validate_services(services)
    assert re.search(why, error)


@pytest.mark.parametrize(
    "services",
    [
        [],
        ["insights[github,pypi,plausible,reddit]"],
        ["auth[org]", "insights[per_user]"],
    ],
)
def test_a_selection_that_is_accepted(services: list[str]) -> None:
    assert ServiceResolver.validate_services(services) == []


def test_evals_on_an_installed_service_are_not_judged_by_the_brackets() -> None:
    """Its answers hold the framework and backend the brackets name none of."""
    assert (
        ServiceResolver.validate_services(["ai[evals]"], installed_services={"ai"})
        == []
    )


def test_services_that_exclude_or_need_each_other() -> None:
    declared = [
        ServiceSpec(name="rival", description="", conflicts=["auth"]),
        ServiceSpec(name="profile", description="", required_services=["auth"]),
    ]
    with mock.patch.dict(SERVICES, {spec.name: spec for spec in declared}):
        validate = ServiceResolver.validate_services
        assert validate(["auth", "rival"]) == [
            "Service 'rival' conflicts with service 'auth'"
        ]
        assert validate(["profile"]) == ["Service 'profile' requires service 'auth'"]
        assert validate(["auth", "profile"]) == []


def test_a_component_the_stack_lacks() -> None:
    lacks = ServiceResolver.get_missing_components_for_services
    assert lacks(["auth"], ["backend"]) == ["database"]
    assert lacks([], ["backend"]) == []
    assert ServiceResolver.validate_service_component_compatibility(
        ["auth"], ["backend"]
    ) == ["Service 'auth' requires component 'database'"]


def test_the_summary_of_what_each_service_requires() -> None:
    assert ServiceResolver.get_service_component_summary(["auth", "ai"]) == {
        "auth": ["backend", "database"],
        "ai": ["backend"],
    }
    assert ServiceResolver.get_service_component_summary([]) == {}


def test_recommended_components() -> None:
    both = ServiceSpec(
        name="both", description="", recommended_components=["worker", "redis"]
    )
    recommend = ServiceResolver.recommend_components_for_services
    with mock.patch.dict(SERVICES, {"both": both}):
        assert recommend(["both"]) == ["redis", "worker"]
    assert recommend(["insights"]) == ["worker"]
    assert recommend(["auth"]) == []
    assert recommend([]) == []


def test_the_services_that_require_a_component() -> None:
    requiring = ServiceResolver.get_services_requiring_component
    assert "auth" in requiring("backend")
    assert "auth" not in requiring("scheduler")
    assert requiring("nonexistent_component") == []


@pytest.mark.parametrize(
    ("services", "components", "merged"),
    [
        ([], [], ([], [], [])),
        (
            ["auth"],
            ["redis"],
            (["backend", "database", "redis"], ["backend", "database"], []),
        ),
        # The worker brings redis; the backend was asked for and required.
        (
            ["auth"],
            ["backend", "worker"],
            (
                ["backend", "database", "redis", "worker"],
                ["backend", "database"],
                ["redis"],
            ),
        ),
    ],
)
def test_services_and_components_chosen_together(
    services: list[str],
    components: list[str],
    merged: tuple[list[str], list[str], list[str]],
) -> None:
    """All of them, what the services added, what the components added."""
    merge = ServiceResolver.merge_service_and_component_selections
    assert merge(services, components) == merged
