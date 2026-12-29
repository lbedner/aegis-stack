"""The secrets component: the encrypted database backend behind
``app.core.secrets``, the way the storage component sits behind
``app.core.storage``. It needs the database, takes a backend axis
(``secrets[database]``, the only value today), and owns one table in its
own Postgres schema."""

import pytest

from aegis.constants import AnswerKeys, ComponentNames
from aegis.core.components import COMPONENTS
from aegis.core.dependency_resolver import DependencyResolver
from aegis.core.migration_generator import get_services_needing_migrations
from aegis.core.option_spec import parse_options
from aegis.core.stack_rules import component_option_answers
from tests.core.conftest import init_answers


def test_the_backend_axis_defaults_to_the_database() -> None:
    spec = COMPONENTS[ComponentNames.SECRETS]
    assert parse_options("secrets", spec) == {"backend": "database"}
    assert component_option_answers("secrets[database]") == {
        AnswerKeys.SECRETS_BACKEND: "database"
    }


def test_selecting_it_pulls_in_the_database() -> None:
    resolved = DependencyResolver.resolve_dependencies(["secrets"])
    assert ComponentNames.DATABASE in resolved


@pytest.mark.parametrize("chosen", [True, False])
def test_the_context_carries_it_and_its_migration(chosen: bool) -> None:
    components = ["database", *["secrets"] * chosen]
    context = init_answers(*components)
    assert context[AnswerKeys.SECRETS] == ("yes" if chosen else "no")
    assert ("secrets" in get_services_needing_migrations(context)) is chosen
    if chosen:
        assert context[AnswerKeys.SECRETS_BACKEND] == "database"
