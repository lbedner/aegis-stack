"""
Tests for the generic option-spec parser (R3 of plugin refactor).

These tests lock in the contract of ``aegis/core/option_spec.py``
independent of any specific service. The per-service parser tests
(``test_ai_service_parser.py`` etc.) cover the service-shaped behaviour;
this file covers the generic mechanics.
"""

from dataclasses import dataclass, field

import pytest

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


@dataclass
class _FakeSpec:
    """Minimal stand-in for ``PluginSpec`` — just ``name`` + ``options``."""

    name: str
    options: list[OptionSpec] = field(default_factory=list)


# ---------------------------------------------------------------------
# is_spec_with_options
# ---------------------------------------------------------------------


class TestIsSpecWithOptions:
    def test_no_brackets(self) -> None:
        assert not is_spec_with_options("ai")

    def test_with_brackets(self) -> None:
        assert is_spec_with_options("ai[sqlite]")

    def test_empty_brackets(self) -> None:
        assert is_spec_with_options("ai[]")

    def test_strips_whitespace(self) -> None:
        assert is_spec_with_options("  ai[sqlite]  ")
        assert not is_spec_with_options("  ai  ")


# ---------------------------------------------------------------------
# parse_options — defaults
# ---------------------------------------------------------------------


class TestParseDefaults:
    def test_bare_name_returns_defaults(self) -> None:
        spec = _FakeSpec(
            name="x",
            options=[
                OptionSpec(
                    name="mode", mode=OptionMode.SINGLE, choices=["a", "b"], default="a"
                ),
                OptionSpec(
                    name="tags",
                    mode=OptionMode.MULTI,
                    choices=["t1", "t2"],
                    default=["t1"],
                ),
                OptionSpec(
                    name="loud", mode=OptionMode.FLAG, choices=["loud"], default=False
                ),
            ],
        )
        assert parse_options("x", spec) == {"mode": "a", "tags": ["t1"], "loud": False}

    def test_empty_brackets_returns_defaults(self) -> None:
        spec = _FakeSpec(
            name="x",
            options=[
                OptionSpec(
                    name="mode", mode=OptionMode.SINGLE, choices=["a"], default="a"
                ),
            ],
        )
        assert parse_options("x[]", spec) == {"mode": "a"}

    def test_no_options_declared_returns_empty_dict(self) -> None:
        assert parse_options("x", _FakeSpec(name="x")) == {}

    def test_multi_default_is_copied(self) -> None:
        """Defaults must not be aliased — mutating one parse result must not
        affect another or the spec.
        """
        default = ["a"]
        spec = _FakeSpec(
            name="x",
            options=[
                OptionSpec(
                    name="tags", mode=OptionMode.MULTI, choices=["a"], default=default
                )
            ],
        )
        r1 = parse_options("x", spec)
        r1["tags"].append("mutated")
        r2 = parse_options("x", spec)
        assert r2["tags"] == ["a"]
        assert default == ["a"]

    def test_flag_default_none_becomes_false(self) -> None:
        spec = _FakeSpec(
            name="x",
            options=[OptionSpec(name="loud", mode=OptionMode.FLAG, choices=["loud"])],
        )
        assert parse_options("x", spec) == {"loud": False}

    def test_single_default_none(self) -> None:
        spec = _FakeSpec(
            name="x",
            options=[OptionSpec(name="mode", mode=OptionMode.SINGLE, choices=["a"])],
        )
        assert parse_options("x", spec) == {"mode": None}


# ---------------------------------------------------------------------
# parse_options — values
# ---------------------------------------------------------------------


class TestParseValues:
    def _spec(self) -> _FakeSpec:
        return _FakeSpec(
            name="svc",
            options=[
                OptionSpec(
                    name="mode", mode=OptionMode.SINGLE, choices=["a", "b"], default="a"
                ),
                OptionSpec(
                    name="tags",
                    mode=OptionMode.MULTI,
                    choices=["t1", "t2", "t3"],
                    default=[],
                ),
                OptionSpec(
                    name="loud", mode=OptionMode.FLAG, choices=["loud"], default=False
                ),
            ],
        )

    def test_single_value(self) -> None:
        assert parse_options("svc[b]", self._spec())["mode"] == "b"

    def test_multi_values_preserve_order(self) -> None:
        result = parse_options("svc[t2,t1]", self._spec())
        assert result["tags"] == ["t2", "t1"]

    def test_flag_present_is_true(self) -> None:
        assert parse_options("svc[loud]", self._spec())["loud"] is True

    def test_mixed_modes_in_one_call(self) -> None:
        result = parse_options("svc[b,t1,t3,loud]", self._spec())
        assert result == {"mode": "b", "tags": ["t1", "t3"], "loud": True}

    def test_whitespace_stripped(self) -> None:
        result = parse_options("svc[ b , t1 ]", self._spec())
        assert result == {"mode": "b", "tags": ["t1"], "loud": False}

    def test_case_insensitive(self) -> None:
        # Bracket values are normalised to lowercase before matching.
        result = parse_options("svc[B,T1,LOUD]", self._spec())
        assert result == {"mode": "b", "tags": ["t1"], "loud": True}


# ---------------------------------------------------------------------
# parse_options — errors
# ---------------------------------------------------------------------


class TestParseErrors:
    def _spec(self) -> _FakeSpec:
        return _FakeSpec(
            name="svc",
            options=[
                OptionSpec(name="mode", mode=OptionMode.SINGLE, choices=["a", "b"]),
                OptionSpec(name="tags", mode=OptionMode.MULTI, choices=["t1", "t2"]),
                OptionSpec(name="loud", mode=OptionMode.FLAG, choices=["loud"]),
            ],
        )

    def test_unknown_value(self) -> None:
        with pytest.raises(ValueError, match="Unknown value 'nope'"):
            parse_options("svc[nope]", self._spec())

    def test_unknown_value_lists_each_options_choices(self) -> None:
        with pytest.raises(ValueError, match=r"Valid mode.*Valid tags.*Valid loud"):
            parse_options("svc[nope]", self._spec())

    def test_duplicate_single_select(self) -> None:
        with pytest.raises(
            ValueError, match="Cannot specify multiple values for 'mode'"
        ):
            parse_options("svc[a,b]", self._spec())

    def test_duplicate_multi_value(self) -> None:
        with pytest.raises(ValueError, match=r"Duplicate value\(s\) for 'tags'"):
            parse_options("svc[t1,t1]", self._spec())

    def test_duplicate_flag(self) -> None:
        with pytest.raises(ValueError, match="Duplicate flag 'loud'"):
            parse_options("svc[loud,loud]", self._spec())

    def test_wrong_base_name(self) -> None:
        with pytest.raises(ValueError, match="Expected 'svc'"):
            parse_options("other[a]", self._spec())

    def test_malformed_brackets(self) -> None:
        with pytest.raises(ValueError, match="Malformed brackets"):
            parse_options("svc[a", self._spec())


# ---------------------------------------------------------------------
# compute_auto_requires
# ---------------------------------------------------------------------


class TestComputeAutoRequires:
    def test_no_options_returns_empty(self) -> None:
        spec = _FakeSpec(name="x")
        assert compute_auto_requires(spec, {}) == []

    def test_option_without_auto_requires_skipped(self) -> None:
        spec = _FakeSpec(
            name="x",
            options=[OptionSpec(name="mode", mode=OptionMode.SINGLE, choices=["a"])],
        )
        assert compute_auto_requires(spec, {"mode": "a"}) == []

    def test_auto_requires_evaluated(self) -> None:
        spec = _FakeSpec(
            name="x",
            options=[
                OptionSpec(
                    name="storage",
                    mode=OptionMode.SINGLE,
                    choices=["memory", "sqlite", "postgres"],
                    default="memory",
                    auto_requires=lambda v: [f"database[{v}]"] if v != "memory" else [],
                ),
            ],
        )
        assert compute_auto_requires(spec, {"storage": "memory"}) == []
        assert compute_auto_requires(spec, {"storage": "sqlite"}) == [
            "database[sqlite]"
        ]
        assert compute_auto_requires(spec, {"storage": "postgres"}) == [
            "database[postgres]"
        ]

    def test_multiple_options_concatenate(self) -> None:
        spec = _FakeSpec(
            name="x",
            options=[
                OptionSpec(
                    name="a",
                    mode=OptionMode.SINGLE,
                    choices=["x"],
                    auto_requires=lambda v: ["one"],
                ),
                OptionSpec(
                    name="b",
                    mode=OptionMode.SINGLE,
                    choices=["y"],
                    auto_requires=lambda v: ["two", "three"],
                ),
            ],
        )
        assert compute_auto_requires(spec, {"a": "x", "b": "y"}) == [
            "one",
            "two",
            "three",
        ]


class TestVariantDelta:
    """``variant_delta`` decides whether a bracket request is already met
    by the project's answers, needs an upgrade, or conflicts.

    Options declare where their value lives in the answers
    (``answer_key``); ordered options (auth level) treat a lower request
    as satisfied, unordered ones (AI framework) treat any mismatch as a
    conflict rather than a silent swap."""

    @staticmethod
    def _auth() -> _FakeSpec:
        return _FakeSpec(
            "auth",
            [
                OptionSpec(
                    name="level",
                    mode=OptionMode.SINGLE,
                    choices=["basic", "rbac", "org"],
                    default="basic",
                    answer_key="auth_level",
                    ordered=True,
                ),
                OptionSpec(
                    name="oauth", mode=OptionMode.FLAG, choices=["oauth"], default=False
                ),
            ],
        )

    @staticmethod
    def _ai() -> _FakeSpec:
        return _FakeSpec(
            "ai",
            [
                OptionSpec(
                    name="framework",
                    mode=OptionMode.SINGLE,
                    choices=["pydantic-ai", "langchain"],
                    default="pydantic-ai",
                    answer_key="ai_framework",
                ),
                OptionSpec(
                    name="providers",
                    mode=OptionMode.MULTI,
                    choices=["anthropic", "ollama", "openai"],
                    default=["openai"],
                    answer_key="ai_providers",
                ),
                OptionSpec(
                    name="rag",
                    mode=OptionMode.FLAG,
                    choices=["rag"],
                    default=False,
                    answer_key="ai_rag",
                ),
            ],
        )

    def test_multi_and_flag_options_name_answers_too(self) -> None:
        """``ai[openai,rag]`` names the providers list and the flag, not
        only single-choice options; before this ``add-service`` could not
        add a provider or a flag to an installed AI service at all (the
        request read as already enabled)."""
        assert variant_answers("ai[openai,rag]", self._ai()) == {
            "ai_providers": ["openai"],
            "ai_rag": True,
        }

    def test_the_shipped_auth_spec_names_its_oauth_answer(self) -> None:
        """``aegis add-service auth[oauth]`` accepted the flag and then
        dropped it: the option carried no ``answer_key``, so the request
        parsed, matched, and named nothing, and ``include_oauth`` stayed
        false. ``aegis init --services auth[oauth]`` honoured it the
        whole time, through a different parser - two doors, one of them
        silent (2026-09-19).

        Against the SHIPPED spec rather than a fake, because the fake is
        what agreed with the bug.
        """
        from aegis.constants import AnswerKeys
        from aegis.core.services import SERVICES

        auth = SERVICES["auth"]
        assert variant_answers("auth[oauth]", auth) == {AnswerKeys.AUTH_OAUTH: True}
        assert variant_answers("auth[rbac,oauth]", auth) == {
            AnswerKeys.AUTH_LEVEL: "rbac",
            AnswerKeys.AUTH_OAUTH: True,
        }

    def test_oauth_can_be_added_to_an_auth_project_that_has_none(self) -> None:
        """The upgrade path the drop broke: a project on basic auth asks
        for oauth and is told it already has auth."""
        from aegis.constants import AnswerKeys
        from aegis.core.services import SERVICES

        installed = {AnswerKeys.AUTH_LEVEL: "basic", AnswerKeys.AUTH_OAUTH: False}
        assert variant_delta("auth[oauth]", SERVICES["auth"], installed) == {
            AnswerKeys.AUTH_OAUTH: True
        }
        # Already granted: nothing to do, and no conflict either.
        assert (
            variant_delta(
                "auth[oauth]",
                SERVICES["auth"],
                {AnswerKeys.AUTH_LEVEL: "basic", AnswerKeys.AUTH_OAUTH: True},
            )
            == {}
        )

    def test_provider_request_merges_with_what_the_project_has(self) -> None:
        """Providers accumulate: ``ai[openai]`` on an ollama project keeps
        ollama and adds openai, as the comma string copier stores."""
        assert variant_delta("ai[openai]", self._ai(), {"ai_providers": "ollama"}) == {
            "ai_providers": "ollama,openai"
        }
        assert variant_delta(
            "ai[openai,anthropic]", self._ai(), {"ai_providers": "ollama,openai"}
        ) == {"ai_providers": "ollama,openai,anthropic"}

    def test_provider_already_held_is_satisfied(self) -> None:
        assert (
            variant_delta("ai[ollama]", self._ai(), {"ai_providers": "ollama,openai"})
            == {}
        )
        assert (
            variant_delta("ai[openai]", self._ai(), {"ai_providers": ["openai"]}) == {}
        )

    def test_flag_turns_on_once(self) -> None:
        assert variant_delta("ai[rag]", self._ai(), {"ai_rag": False}) == {
            "ai_rag": True
        }
        assert variant_delta("ai[rag]", self._ai(), {}) == {"ai_rag": True}
        assert variant_delta("ai[rag]", self._ai(), {"ai_rag": True}) == {}

    def test_missing_service_returns_every_requested_option(self) -> None:
        assert variant_delta("auth[org]", self._auth(), {}) == {"auth_level": "org"}

    def test_no_brackets_requests_nothing(self) -> None:
        assert variant_delta("auth", self._auth(), {"auth_level": "basic"}) == {}

    def test_ordered_option_already_at_or_above_is_satisfied(self) -> None:
        assert variant_delta("auth[org]", self._auth(), {"auth_level": "org"}) == {}
        assert variant_delta("auth[basic]", self._auth(), {"auth_level": "org"}) == {}

    def test_ordered_option_below_needs_upgrade(self) -> None:
        assert variant_delta("auth[org]", self._auth(), {"auth_level": "basic"}) == {
            "auth_level": "org"
        }

    def test_installed_without_a_recorded_level_needs_the_request(self) -> None:
        """Auth installed before levels existed, or a hand-edited answer
        that is not a choice: treated as unset, so the request applies."""
        assert variant_delta("auth[rbac]", self._auth(), {"include_auth": True}) == {
            "auth_level": "rbac"
        }
        assert variant_delta("auth[rbac]", self._auth(), {"auth_level": "weird"}) == {
            "auth_level": "rbac"
        }

    def test_options_without_answer_key_are_ignored(self) -> None:
        """Flags such as ``oauth`` have no project-level answer to compare;
        they never drive an upgrade."""
        assert variant_delta("auth[oauth]", self._auth(), {"auth_level": "basic"}) == {}

    def test_unordered_mismatch_is_a_conflict(self) -> None:
        with pytest.raises(VariantConflictError, match="ai_framework"):
            variant_delta("ai[langchain]", self._ai(), {"ai_framework": "pydantic-ai"})

    @staticmethod
    def _backend() -> _FakeSpec:
        return _FakeSpec(
            "ai",
            [
                OptionSpec(
                    name="backend",
                    mode=OptionMode.SINGLE,
                    choices=["memory", "sqlite", "postgres"],
                    default="memory",
                    answer_key="ai_backend",
                    upgrades_from="memory",
                )
            ],
        )

    def test_leaving_a_choice_that_holds_nothing_is_an_upgrade(self) -> None:
        """Memory keeps nothing a database would lose, so ``ai[sqlite]`` on a
        memory project moves it; the request is otherwise a conflict."""
        assert variant_delta(
            "ai[sqlite]", self._backend(), {"ai_backend": "memory"}
        ) == {"ai_backend": "sqlite"}

    def test_asking_for_that_choice_once_past_it_is_satisfied(self) -> None:
        assert (
            variant_delta("ai[memory]", self._backend(), {"ai_backend": "sqlite"}) == {}
        )

    def test_between_two_choices_that_hold_data_is_still_a_conflict(self) -> None:
        with pytest.raises(VariantConflictError, match="ai_backend"):
            variant_delta("ai[postgres]", self._backend(), {"ai_backend": "sqlite"})

    def test_a_switchable_choice_moves_when_asked_for(self) -> None:
        """An inference engine's models live outside the project: a request
        for the other engine moves it, and the real spec says so."""
        from aegis.core.components import COMPONENTS

        inference = COMPONENTS["inference"]
        ollama = {"inference_engine": "ollama"}
        llamacpp = {"inference_engine": "llamacpp"}
        asked = {"deliberate": True}
        assert variant_delta("inference[llamacpp]", inference, ollama, **asked) == (
            llamacpp
        )
        assert (
            variant_delta("inference[ollama]", inference, llamacpp, **asked) == ollama
        )
        assert variant_delta("inference[ollama]", inference, ollama, **asked) == {}

    @pytest.mark.parametrize(
        ("key", "server"),
        [
            ("inference_speech", "kokoro_fastapi"),
            ("inference_hearing", "speaches"),
            ("inference_embeddings", "embeddings"),
        ],
    )
    def test_an_installed_inference_takes_a_server_later(
        self, key: str, server: str
    ) -> None:
        """No speech, hearing or embeddings server holds nothing, so adding one later is
        an upgrade, and asking for it again once it runs is satisfied."""
        from aegis.core.components import COMPONENTS

        inference = COMPONENTS["inference"]
        none, chosen = {key: "none"}, {key: server}
        assert variant_delta(f"inference[{server}]", inference, none) == chosen
        assert variant_delta(f"inference[{server}]", inference, chosen) == {}

    def test_asking_for_no_speech_server_once_one_runs_is_satisfied(self) -> None:
        from aegis.core.components import COMPONENTS

        kokoro = {"inference_speech": "kokoro_fastapi"}
        assert variant_delta("inference[none]", COMPONENTS["inference"], kokoro) == {}

    def test_a_dependency_never_switches_it(self) -> None:
        """A plugin needing ``inference[ollama]`` on a llama.cpp project is a
        conflict, not a quiet move: the resolver does not ask deliberately."""
        from aegis.core.components import COMPONENTS

        llamacpp = {"inference_engine": "llamacpp"}
        with pytest.raises(VariantConflictError, match="inference_engine"):
            variant_delta("inference[ollama]", COMPONENTS["inference"], llamacpp)

    def test_fresh_install_ignores_recorded_defaults(self) -> None:
        """Copier records ``ai_backend: memory`` even when AI is not
        installed. A fresh ``ai[sqlite]`` names sqlite and compares with
        nothing; only ``variant_delta`` looks at the project."""
        ai = _FakeSpec(
            "ai",
            [
                OptionSpec(
                    name="backend",
                    mode=OptionMode.SINGLE,
                    choices=["memory", "sqlite", "postgres"],
                    default="memory",
                    answer_key="ai_backend",
                )
            ],
        )
        assert variant_answers("ai[sqlite]", ai) == {"ai_backend": "sqlite"}
        assert variant_answers("ai", ai) == {}
        with pytest.raises(VariantConflictError):
            variant_delta("ai[sqlite]", ai, {"ai_backend": "memory"})

    def test_unordered_match_is_satisfied(self) -> None:
        assert (
            variant_delta("ai[langchain]", self._ai(), {"ai_framework": "langchain"})
            == {}
        )
