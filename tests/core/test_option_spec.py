"""``name[option, ...]`` read against any spec's options: what it means, what
it brings, and what it would change on a project that has the part.

Each service's own options are tested beside its parser
(``test_ai_service_parser.py`` and the others).
"""

from dataclasses import dataclass, field
from typing import Any

import pytest

from aegis.constants import AnswerKeys
from aegis.core.components import COMPONENTS
from aegis.core.option_spec import (
    OptionMode,
    OptionSpec,
    VariantConflictError,
    compute_auto_requires,
    is_spec_with_options,
    parse_options,
    variant_answers,
    variant_delta,
)
from aegis.core.services import SERVICES

SINGLE, MULTI, FLAG = OptionMode.SINGLE, OptionMode.MULTI, OptionMode.FLAG


@dataclass
class _Spec:
    """What the parser reads of a ``PluginSpec``."""

    name: str
    options: list[OptionSpec] = field(default_factory=list)


SVC = _Spec(
    "svc",
    [
        OptionSpec("mode", SINGLE, ["a", "b"], default="a"),
        OptionSpec("size", SINGLE, ["big"]),
        OptionSpec("tags", MULTI, ["t1", "t2", "t3"], default=["t1"]),
        OptionSpec("marks", MULTI, ["m1"]),
        OptionSpec("loud", FLAG, ["loud"]),
    ],
)
PLAIN = {"mode": "a", "size": None, "tags": ["t1"], "marks": [], "loud": False}

AUTH = _Spec(
    "auth",
    [
        OptionSpec(
            "level",
            SINGLE,
            ["basic", "rbac", "org"],
            default="basic",
            answer_key="auth_level",
            ordered=True,
        ),
        OptionSpec("oauth", FLAG, ["oauth"]),
    ],
)
AI = _Spec(
    "ai",
    [
        OptionSpec(
            "framework",
            SINGLE,
            ["pydantic-ai", "langchain"],
            default="pydantic-ai",
            answer_key="ai_framework",
        ),
        OptionSpec(
            "backend",
            SINGLE,
            ["memory", "sqlite", "postgres"],
            default="memory",
            answer_key="ai_backend",
            upgrades_from="memory",
        ),
        OptionSpec(
            "providers",
            MULTI,
            ["anthropic", "ollama", "openai"],
            default=["openai"],
            answer_key="ai_providers",
        ),
        OptionSpec("rag", FLAG, ["rag"], answer_key="ai_rag"),
    ],
)
SHIPPED_AUTH, INFERENCE = SERVICES["auth"], COMPONENTS["inference"]
BASIC, OAUTH = {AnswerKeys.AUTH_LEVEL: "basic"}, {AnswerKeys.AUTH_OAUTH: True}
OLLAMA, LLAMACPP = {"inference_engine": "ollama"}, {"inference_engine": "llamacpp"}


@pytest.mark.parametrize(
    ("asked", "has"),
    [
        ("ai", False),
        ("  ai  ", False),
        ("ai[]", True),
        ("ai[sqlite]", True),
        ("  ai[sqlite]  ", True),
    ],
)
def test_whether_it_names_options(asked: str, has: bool) -> None:
    assert is_spec_with_options(asked) is has


@pytest.mark.parametrize(
    ("asked", "said"),
    [
        ("svc", {}),
        ("svc[]", {}),
        ("svc[b]", {"mode": "b"}),
        ("svc[loud]", {"loud": True}),
        # Values stay in the order they were named.
        ("svc[t2,t1]", {"tags": ["t2", "t1"]}),
        ("svc[b,t1,t3,loud]", {"mode": "b", "tags": ["t1", "t3"], "loud": True}),
        # With any space, in any case.
        ("svc[ b , t2 ]", {"mode": "b", "tags": ["t2"]}),
        ("svc[B,T2,LOUD]", {"mode": "b", "tags": ["t2"], "loud": True}),
    ],
)
def test_what_is_asked_for(asked: str, said: dict[str, Any]) -> None:
    assert parse_options(asked, SVC) == PLAIN | said


@pytest.mark.parametrize(
    ("asked", "why"),
    [
        (
            "svc[nope]",
            r"Unknown value 'nope'.*Valid mode: a, b\..*Valid tags: t1.*Valid loud",
        ),
        ("svc[a,b]", "Cannot specify multiple values for 'mode'"),
        ("svc[t1,t1]", r"Duplicate value\(s\) for 'tags'"),
        ("svc[loud,loud]", "Duplicate flag 'loud'"),
        ("other[a]", "Expected 'svc'"),
        ("svc[a", "Malformed brackets"),
    ],
)
def test_what_is_refused(asked: str, why: str) -> None:
    with pytest.raises(ValueError, match=why):
        parse_options(asked, SVC)


def test_a_default_is_not_shared_between_requests() -> None:
    parse_options("svc", SVC)["tags"].append("changed")
    assert parse_options("svc", SVC) == PLAIN


def test_a_part_without_options_has_and_brings_nothing() -> None:
    assert parse_options("x", _Spec("x")) == {}
    assert compute_auto_requires(_Spec("x"), {}) == []


@pytest.mark.parametrize(
    ("parsed", "brings"),
    [
        ({"mode": "a"}, []),
        ({"storage": "memory"}, []),
        ({"storage": "sqlite"}, ["database[sqlite]"]),
        ({"storage": "postgres"}, ["database[postgres]"]),
        ({"storage": "sqlite", "queue": "q"}, ["database[sqlite]", "redis", "worker"]),
    ],
)
def test_what_an_options_value_brings(
    parsed: dict[str, Any], brings: list[str]
) -> None:
    def database(value: str) -> list[str]:
        return [] if value == "memory" else [f"database[{value}]"]

    engines = ["memory", "sqlite", "postgres"]
    options = [
        OptionSpec("mode", SINGLE, ["a"]),
        OptionSpec("storage", SINGLE, engines, auto_requires=database),
        OptionSpec("queue", SINGLE, ["q"], auto_requires=lambda _: ["redis", "worker"]),
    ]
    assert compute_auto_requires(_Spec("x", options), parsed) == brings


@pytest.mark.parametrize(
    ("spec", "asked", "named"),
    [
        (AI, "ai", {}),
        (AI, "ai[sqlite]", {"ai_backend": "sqlite"}),
        (AI, "ai[openai,rag]", {"ai_providers": ["openai"], "ai_rag": True}),
        # The shipped spec: its oauth once had no ``answer_key``, so
        # ``add-service auth[oauth]`` took the flag and dropped it.
        (SHIPPED_AUTH, "auth[oauth]", OAUTH),
        (SHIPPED_AUTH, "auth[rbac,oauth]", {AnswerKeys.AUTH_LEVEL: "rbac"} | OAUTH),
    ],
)
def test_the_answers_a_request_names(
    spec: Any, asked: str, named: dict[str, Any]
) -> None:
    assert variant_answers(asked, spec) == named


@pytest.mark.parametrize(
    ("spec", "asked", "holds", "changes"),
    [
        # An ordered option moves up only.
        (AUTH, "auth", {"auth_level": "basic"}, {}),
        (AUTH, "auth[basic]", {"auth_level": "org"}, {}),
        (AUTH, "auth[org]", {"auth_level": "org"}, {}),
        (AUTH, "auth[org]", {"auth_level": "basic"}, {"auth_level": "org"}),
        # A level not recorded, or not a level, is no level.
        (AUTH, "auth[org]", {}, {"auth_level": "org"}),
        (AUTH, "auth[rbac]", {"include_auth": True}, {"auth_level": "rbac"}),
        (AUTH, "auth[rbac]", {"auth_level": "weird"}, {"auth_level": "rbac"}),
        # An option with no answer to compare changes nothing.
        (AUTH, "auth[oauth]", {"auth_level": "basic"}, {}),
        (SHIPPED_AUTH, "auth[oauth]", BASIC | {AnswerKeys.AUTH_OAUTH: False}, OAUTH),
        (SHIPPED_AUTH, "auth[oauth]", BASIC | OAUTH, {}),
        (AI, "ai[langchain]", {"ai_framework": "langchain"}, {}),
        # Providers add to those the project has, as copier stores them.
        (
            AI,
            "ai[openai]",
            {"ai_providers": "ollama"},
            {"ai_providers": "ollama,openai"},
        ),
        (
            AI,
            "ai[openai,anthropic]",
            {"ai_providers": "ollama,openai"},
            {"ai_providers": "ollama,openai,anthropic"},
        ),
        (AI, "ai[ollama]", {"ai_providers": "ollama,openai"}, {}),
        (AI, "ai[openai]", {"ai_providers": ["openai"]}, {}),
        # A flag turns on once.
        (AI, "ai[rag]", {}, {"ai_rag": True}),
        (AI, "ai[rag]", {"ai_rag": False}, {"ai_rag": True}),
        (AI, "ai[rag]", {"ai_rag": True}, {}),
        # Memory holds nothing a database would lose.
        (AI, "ai[sqlite]", {"ai_backend": "memory"}, {"ai_backend": "sqlite"}),
        (AI, "ai[memory]", {"ai_backend": "sqlite"}, {}),
        # Nor does having no server of a kind.
        *(
            (INFERENCE, f"inference[{server}]", {key: held}, changes)
            for key, server in (
                ("inference_speech", "kokoro_fastapi"),
                ("inference_hearing", "speaches"),
                ("inference_embeddings", "embeddings"),
            )
            for held, changes in (("none", {key: server}), (server, {}))
        ),
        (INFERENCE, "inference[none]", {"inference_speech": "kokoro_fastapi"}, {}),
    ],
)
def test_what_a_request_changes(
    spec: Any, asked: str, holds: dict[str, Any], changes: dict[str, Any]
) -> None:
    assert variant_delta(asked, spec, holds) == changes


@pytest.mark.parametrize(
    ("spec", "asked", "holds"),
    [
        (AI, "ai[langchain]", {"ai_framework": "pydantic-ai"}),
        # Both hold data.
        (AI, "ai[postgres]", {"ai_backend": "sqlite"}),
        # A plugin that needs the other engine does not move it.
        (INFERENCE, "inference[ollama]", LLAMACPP),
    ],
)
def test_a_choice_that_cannot_move_is_a_conflict(
    spec: Any, asked: str, holds: dict[str, str]
) -> None:
    ((key, value),) = holds.items()
    with pytest.raises(VariantConflictError, match=f"{key}='{value}'"):
        variant_delta(asked, spec, holds)


@pytest.mark.parametrize(
    ("asked", "holds", "changes"),
    [
        ("inference[llamacpp]", OLLAMA, LLAMACPP),
        ("inference[ollama]", LLAMACPP, OLLAMA),
        ("inference[ollama]", OLLAMA, {}),
    ],
)
def test_an_engine_moves_when_the_user_asks(
    asked: str, holds: dict[str, str], changes: dict[str, str]
) -> None:
    """Its models live outside the project."""
    assert variant_delta(asked, INFERENCE, holds, deliberate=True) == changes


@pytest.mark.parametrize(
    ("service", "plaid", "snaptrade"),
    [
        ("finance", True, True),
        ("finance[plaid]", True, False),
        ("finance[snaptrade]", False, True),
        ("finance[plaid,snaptrade]", True, True),
    ],
)
def test_finance_providers(service: str, plaid: bool, snaptrade: bool) -> None:
    from aegis.core.template_generator import TemplateGenerator

    context = TemplateGenerator(
        "demo", [], selected_services=[service]
    ).get_template_context()
    assert context[AnswerKeys.FINANCE_PLAID] is plaid
    assert context[AnswerKeys.FINANCE_SNAPTRADE] is snaptrade


def test_unknown_finance_provider() -> None:
    with pytest.raises(ValueError, match="bogus"):
        parse_options("finance[bogus]", SERVICES["finance"])
