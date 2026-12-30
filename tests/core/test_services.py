"""The service registry: what each entry says, and how the CLI groups them."""

from aegis.core.file_manifest import iter_cleanup_paths
from aegis.core.option_spec import parse_options
from aegis.core.plugins.spec import PartCategory
from aegis.core.services import (
    SERVICE_GROUPS,
    SERVICES,
    get_service_dependencies,
    services_in,
)


def test_services_group_by_category() -> None:
    """The CLI lists and offers services by their category, the app's own
    first: auth, whose setup asks about the database, comes first."""
    assert SERVICE_GROUPS[0] is PartCategory.APP
    assert list(services_in(PartCategory.APP))[0] == "auth"
    grouped = [name for c in SERVICE_GROUPS for name in services_in(c)]
    assert sorted(grouped) == sorted(SERVICES)  # each once, none left out


def test_each_is_kept_under_its_own_name_and_described() -> None:
    assert {key: spec.name for key, spec in SERVICES.items()} == {
        k: k for k in SERVICES
    }
    assert all(spec.description.strip() for spec in SERVICES.values())


def test_experimental_is_a_field_never_a_word_in_the_prose() -> None:
    """Code acts on a field: a badge in listings, a warning on add-service."""
    assert SERVICES["finance"].experimental and not SERVICES["auth"].experimental
    prose = [spec.description + spec.long_description for spec in SERVICES.values()]
    assert not [text for text in prose if "experimental" in text.lower()]


def test_the_graphql_client_ships_only_with_insights() -> None:
    """Meant for insights' GitHub source (nothing reads it yet): a stack
    without insights carried it, and its test, unused."""
    removed = set(iter_cleanup_paths(SERVICES["insights"], selected=False))
    assert {"app/core/graphql.py", "tests/core/test_graphql_client.py"} <= removed


def test_the_tracker_reads_github_where_no_provider_is_named() -> None:
    for asked in ("tracker", "tracker[github]"):
        options = parse_options(asked, SERVICES["tracker"])
        assert options["providers"] == ["github"]


def test_a_services_dependencies_are_the_callers_to_change() -> None:
    needed = get_service_dependencies("auth")
    assert {"backend", "database"} <= set(needed)
    needed.append("test")
    assert "test" not in get_service_dependencies("auth")
    assert get_service_dependencies("nonexistent") == []
