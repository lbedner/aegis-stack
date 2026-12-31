"""The menu's rules (``aegis.core.rules``): each one is data an agent can
read before a selection is made, and each is held to what enforces it, so
the two never tell different stories."""

import inspect
import shlex

import pytest

from aegis.core import selection, service_resolver, stack_rules
from aegis.core.component_utils import split_bracket_list
from aegis.core.components import COMPONENTS
from aegis.core.menu import menu
from aegis.core.rules import RULES, Rule
from aegis.core.selection import TYPED_AXES, SelectionError, init_command_for
from aegis.core.services import SERVICES

REFUSES = [rule for rule in RULES if not rule.brings]
BRINGS = [rule for rule in RULES if rule.brings]

# The checks each refusing rule speaks for. A ``*_rule`` function in one of
# the scanned modules that no rule claims fails below.
ENFORCED = {
    "project-name": [selection.project_name_rule],
    "python-version": [selection.python_version_rule],
    "blueprint": [selection.blueprint_rule],
    "required-components": [],
    "scheduler-database-engine": [selection._scheduler_rule],
    "ai-database-engine": [selection._ai_database_rule],
    "local-provider-engine": [
        stack_rules.local_engine_rule,
        selection._local_provider_rule,
    ],
    "inference-runs-something": [stack_rules.idle_inference_rule],
    "rag-embedder": [stack_rules.embedder_rule, selection._embedder_rule],
    "rag-embed-place": [stack_rules.embed_place_rule],
    "insights-per-user": [service_resolver.per_user_rule],
    "evals-harness": [stack_rules.evals_rule],
}
# The option (or part) whose values bring each bringing rule's component.
HOOKS = {
    "auth-database": "auth.engine",
    "ai-storage-database": "ai.backend",
    "scheduler-database": "scheduler.backend",
    "ai-inference": "ai",
}


def _command(rule: Rule) -> str:
    example = rule.example
    return init_command_for(
        example.get("name", "demo"),
        example.get("components"),
        example.get("services"),
        python_version=example.get("python_version"),
        blueprint=example.get("blueprint"),
    )


@pytest.mark.parametrize("rule", REFUSES, ids=lambda rule: rule.name)
def test_a_refusing_rule_names_a_selection_init_refuses(rule: Rule) -> None:
    with pytest.raises(SelectionError):
        _command(rule)


@pytest.mark.parametrize("rule", BRINGS, ids=lambda rule: rule.name)
def test_a_bringing_rule_names_what_its_selection_brings(rule: Rule) -> None:
    words = shlex.split(_command(rule))
    brought = split_bracket_list(words[words.index("--components") + 1])
    assert rule.brings in brought


def test_every_rule_function_is_a_rule_in_the_menu() -> None:
    """A check written beside the others, with no rule that says it."""
    assert set(ENFORCED) == {rule.name for rule in REFUSES}
    found = {
        function
        for module in (selection, stack_rules, service_resolver)
        for name, function in inspect.getmembers(module, inspect.isfunction)
        if name.endswith("_rule") and function.__module__ == module.__name__
    }
    claimed = {check for checks in ENFORCED.values() for check in checks}
    assert found == claimed, sorted(f.__name__ for f in found ^ claimed)


def test_every_option_that_brings_a_component_is_a_rule() -> None:
    assert set(HOOKS) == {rule.name for rule in BRINGS}
    specs = {**COMPONENTS, **SERVICES}
    hooks = {
        f"{name}.{option.name}"
        for name, spec in specs.items()
        for option in spec.options or []
        if option.auto_requires
    }
    hooks |= {
        f"{name}.{axis.name}" for name, axis in TYPED_AXES.items() if axis.auto_requires
    }
    hooks |= {name for name, spec in specs.items() if spec.auto_requires}
    assert hooks == set(HOOKS.values())


def test_the_menu_carries_the_rules() -> None:
    listed = {rule["name"]: rule for rule in menu()["rules"]}
    assert list(listed) == [rule.name for rule in RULES]
    assert listed["rag-embedder"]["kind"] == "refuses"
    assert listed["ai-inference"]["brings"] == "inference[no_chat,embeddings]"


@pytest.mark.parametrize(
    ("components", "services", "backend", "database"),
    [
        ("database[postgres]", "ai[sqlite]", "sqlite", "postgres"),
        ("database[sqlite]", "ai[postgres]", "postgres", "sqlite"),
        ("database[neon]", "ai[sqlite]", "sqlite", "postgres"),
        (None, "ai[sqlite],auth[postgres]", "sqlite", "postgres"),
    ],
)
def test_ai_storage_and_database_engines_must_match(
    components: str | None,
    services: str,
    backend: str,
    database: str,
) -> None:
    with pytest.raises(SelectionError) as refused:
        init_command_for("demo", components, services)
    message = refused.value.rules[0]
    assert backend in message and database in message


@pytest.mark.parametrize(
    ("components", "services"),
    [
        ("database[neon]", "ai[postgres]"),
        ("database", "ai[sqlite]"),
        ("database", "ai[postgres]"),
        ("database", "ai[memory]"),
        ("database", "ai"),
        ("database[postgres]", "ai[memory]"),
        ("database[postgres]", "ai"),
        (None, "ai"),
        (None, "ai[memory]"),
        (None, "ai[postgres],auth[postgres]"),
    ],
)
def test_ai_storage_and_database_that_agree_are_accepted(
    components: str | None, services: str
) -> None:
    init_command_for("demo", components, services)


def test_every_blueprint_and_stack_is_accepted() -> None:
    from aegis.blueprints import BLUEPRINTS
    from tests.cli._stacks import STACK_COMBINATIONS

    for slug in sorted(BLUEPRINTS):
        init_command_for("demo", None, None, blueprint=slug)
    for stack in STACK_COMBINATIONS:
        init_command_for(
            "demo",
            ",".join(stack.components) or None,
            ",".join(stack.services) or None,
        )
