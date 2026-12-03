"""
Tests for ``aegis.core.plugins.resolver`` (#776).

Forward dependency resolution: given a target plugin, walk its
``required_*`` fields transitively and produce an install plan.
"""

from __future__ import annotations

import pytest

from aegis.core.option_spec import VariantConflictError
from aegis.core.plugins.resolver import (
    CircularDependencyError,
    ResolutionResult,
    UnknownDependencyError,
    format_plan,
    resolve_dependencies,
)
from aegis.core.plugins.spec import PluginKind, PluginSpec


def _spec(name: str, kind: PluginKind = PluginKind.SERVICE, **kwargs) -> PluginSpec:
    return PluginSpec(name=name, kind=kind, description="", **kwargs)


AI: dict[str, object] = {"include_ai": True, "ai_providers": "anthropic"}


def _inference(engine: str, on: bool | str = True) -> dict[str, object]:
    """A project's answers with an inference component on ``engine``."""
    return {"include_inference": on, "inference_engine": engine}


class TestNoDeps:
    def test_target_with_no_deps_yields_empty_plan(self) -> None:
        target = _spec("standalone")
        result = resolve_dependencies(target, answers={}, registry={})
        assert result.is_empty


class TestComponentDeps:
    def test_missing_component_queued(self) -> None:
        target = _spec("scraper", required_components=["database"])
        registry = {
            "scraper": target,
            "database": _spec("database", kind=PluginKind.COMPONENT),
        }
        # Project doesn't have database installed.
        result = resolve_dependencies(target, answers={}, registry=registry)
        assert [d.name for d in result.to_install] == ["database"]
        assert result.to_install[0].kind == PluginKind.COMPONENT

    def test_already_installed_component_skipped(self) -> None:
        target = _spec("scraper", required_components=["database"])
        registry = {
            "scraper": target,
            "database": _spec("database", kind=PluginKind.COMPONENT),
        }
        result = resolve_dependencies(
            target, answers={"include_database": True}, registry=registry
        )
        assert result.is_empty

    def test_core_components_never_queued(self) -> None:
        """``backend`` / ``frontend`` are CORE_COMPONENTS — always
        present in any aegis project. Listing them as required is
        harmless and the resolver shouldn't queue them."""
        target = _spec("scraper", required_components=["backend"])
        registry = {"scraper": target}
        result = resolve_dependencies(target, answers={}, registry=registry)
        assert result.is_empty


class TestServiceDeps:
    def test_missing_service_queued(self) -> None:
        target = _spec("stripe", required_services=["auth"])
        registry = {
            "stripe": target,
            "auth": _spec("auth"),
        }
        result = resolve_dependencies(target, answers={}, registry=registry)
        assert [d.name for d in result.to_install] == ["auth"]


class TestBracketVariants:
    """A dep like ``auth[org]`` is a request for a service AT a level.
    Presence of the base service is not enough; the resolver compares the
    requested variant against the project's answers and queues an
    upgrade when the project falls short."""

    @staticmethod
    def _auth() -> PluginSpec:
        """The real auth spec: its level option carries the answer key and
        ordering the resolver relies on."""
        from aegis.core.services import SERVICES

        return SERVICES["auth"]

    @classmethod
    def _registry(cls, target: PluginSpec) -> dict[str, PluginSpec]:
        """Target, the real auth spec, and the database component auth
        itself requires; every test marks database installed so only
        auth's own state is under test."""
        return {
            target.name: target,
            "auth": cls._auth(),
            "database": _spec("database", kind=PluginKind.COMPONENT),
        }

    @pytest.mark.parametrize(
        ("requires", "has"),
        [("ai[anthropic,rag]", {}), ("ai[rag,embed_server]", AI)],
        ids=["new-ai", "installed-ai"],
    )
    def test_a_required_service_brings_what_its_option_values_need(
        self, requires: str, has: dict[str, object]
    ) -> None:
        """As ``add-service`` would: RAG beside a provider with no
        embedding model brings the embeddings server and embeds through
        it, on a project that already has the AI service too, so the plan
        shows it before it is agreed."""
        target = _spec("notes", required_services=[requires])
        result = resolve_dependencies(target, answers=dict(has))
        by_name = {d.name: d for d in result.to_install}
        assert by_name["inference"].variant == "inference[no_chat,embeddings]"
        assert by_name["ai"].answers_delta["ai_rag_embed_server"] is True
        names = [d.name for d in result.to_install]
        assert names.index("inference") < names.index("ai")

    @pytest.mark.parametrize("on", [True, "yes"])
    def test_a_required_service_keeps_the_inference_the_project_has(
        self, on: bool | str
    ) -> None:
        """Its brackets would bring another engine; the project's stays,
        and RAG embeds where that leaves it (here, in the app). An old
        answers file's ``"yes"`` reads as on."""
        target = _spec("notes", required_services=["ai[anthropic,rag]"])
        result = resolve_dependencies(target, answers=_inference("llamacpp", on))
        by_name = {d.name: d for d in result.to_install}
        assert "inference" not in by_name
        assert by_name["ai"].answers_delta["ai_rag_embed_server"] is False

    @pytest.mark.parametrize("on", [True, "yes"])
    def test_an_inference_that_embeds_serves_the_rag_asked_for(
        self, on: bool | str
    ) -> None:
        """Ollama embeds: nothing is brought and nothing refused."""
        target = _spec("notes", required_services=["ai[rag,embed_server]"])
        result = resolve_dependencies(target, answers=AI | _inference("ollama", on))
        assert [d.name for d in result.to_install] == ["ai"]

    @pytest.mark.parametrize(
        ("requires", "has", "components"),
        [
            ("ai[rag,embed_server]", AI | _inference("llamacpp"), []),
            ("ai[anthropic,rag,embed_server]", _inference("llamacpp"), []),
            ("ai[llamacpp]", AI | _inference("ollama"), []),
            ("ai[rag,embed_server]", AI, ["inference[llamacpp]"]),
            ("ai[ollama]", AI, ["inference[llamacpp]"]),
        ],
        ids=[
            "installed-ai-no-embedder",
            "new-ai-no-embedder",
            "provider-other-engine",
            "planned-inference-no-embedder",
            "planned-inference-other-engine",
        ],
    )
    def test_what_the_inference_cannot_serve_is_refused(
        self, requires: str, has: dict[str, object], components: list[str]
    ) -> None:
        """The inference the project has, or the plan already brings,
        stays as it is: RAG through a server it has none to embed with,
        or a local provider beside another engine, is refused while
        planning, not after the plan is agreed."""
        target = _spec(
            "notes", required_components=components, required_services=[requires]
        )
        with pytest.raises(VariantConflictError):
            resolve_dependencies(target, answers=dict(has))

    def test_an_embeddings_server_the_plan_adds_serves_the_rag_asked_for(
        self,
    ) -> None:
        """Judged against the plan, not the project alone: the same
        plugin gives the project's inference the server RAG needs."""
        target = _spec(
            "notes",
            required_components=["inference[embeddings]"],
            required_services=["ai[rag,embed_server]"],
        )
        result = resolve_dependencies(target, answers=AI | _inference("llamacpp"))
        assert [d.name for d in result.to_install] == ["inference", "ai"]

    def test_missing_service_is_queued_with_its_variant(self) -> None:
        target = _spec("stripe", required_services=["auth[org]"])
        registry = self._registry(target)
        result = resolve_dependencies(
            target, answers={"include_database": True}, registry=registry
        )
        (dep,) = result.to_install
        assert dep.name == "auth"
        assert dep.variant == "auth[org]"
        assert dep.answers_delta == {"auth_level": "org"}

    def test_missing_service_ignores_stale_default_answers(self) -> None:
        """Answers hold ``auth_level: basic`` from an earlier install or a
        copier default while ``include_auth`` is false. The service is
        absent, so the request is applied, never compared."""
        target = _spec("stripe", required_services=["auth[org]"])
        registry = self._registry(target)
        result = resolve_dependencies(
            target,
            answers={
                "include_database": True,
                "include_auth": False,
                "auth_level": "basic",
            },
            registry=registry,
        )
        (dep,) = result.to_install
        assert dep.answers_delta == {"auth_level": "org"}

    def test_lower_level_installed_is_queued_as_upgrade(self) -> None:
        target = _spec("stripe", required_services=["auth[org]"])
        registry = self._registry(target)
        result = resolve_dependencies(
            target,
            answers={
                "include_database": True,
                "include_auth": True,
                "auth_level": "basic",
            },
            registry=registry,
        )
        (dep,) = result.to_install
        assert dep.name == "auth"
        assert dep.answers_delta == {"auth_level": "org"}

    def test_same_level_installed_is_satisfied(self) -> None:
        target = _spec("stripe", required_services=["auth[org]"])
        registry = self._registry(target)
        result = resolve_dependencies(
            target,
            answers={
                "include_database": True,
                "include_auth": True,
                "auth_level": "org",
            },
            registry=registry,
        )
        assert result.is_empty

    def test_base_name_dep_on_installed_service_is_satisfied(self) -> None:
        """No brackets means any level will do."""
        target = _spec("stripe", required_services=["auth"])
        registry = self._registry(target)
        result = resolve_dependencies(
            target,
            answers={
                "include_database": True,
                "include_auth": True,
                "auth_level": "basic",
            },
            registry=registry,
        )
        assert result.is_empty

    def test_bracket_variant_already_installed_component_skipped(self) -> None:
        """A component with no declared options still collapses to
        presence: ``database[sqlite]`` against ``include_database: true``
        must not re-queue."""
        target = _spec("stripe", required_components=["database[sqlite]"])
        registry = {
            "stripe": target,
            "database": _spec("database", kind=PluginKind.COMPONENT),
        }
        result = resolve_dependencies(
            target, answers={"include_database": True}, registry=registry
        )
        assert result.is_empty


class TestTransitive:
    def test_deepest_first_ordering(self) -> None:
        """``stripe → auth → database`` should install ``database``
        first, then ``auth``, then leave the caller to install ``stripe``.
        Topological order means deps before dependents."""
        database = _spec("database", kind=PluginKind.COMPONENT)
        auth = _spec("auth", required_components=["database"])
        stripe = _spec("stripe", required_services=["auth"])

        registry = {"database": database, "auth": auth, "stripe": stripe}
        result = resolve_dependencies(stripe, answers={}, registry=registry)
        assert [d.name for d in result.to_install] == ["database", "auth"]


class TestPluginDeps:
    def test_unresolved_plugin_dep(self) -> None:
        """Plugin dep that isn't pip-installed (not in registry) lands
        in ``unresolved_plugins`` rather than ``to_install``."""
        target = _spec("dashboard", required_plugins=["base"])
        registry = {"dashboard": target}  # base not registered
        result = resolve_dependencies(target, answers={}, registry=registry)
        assert result.unresolved_plugins == ["base"]
        assert not result.to_install

    def test_resolved_plugin_dep_queued(self) -> None:
        base = _spec("base")
        target = _spec("dashboard", required_plugins=["base"])
        registry = {"dashboard": target, "base": base}
        # Plugin not yet in project's _plugins.
        result = resolve_dependencies(target, answers={}, registry=registry)
        assert [d.name for d in result.to_install] == ["base"]

    def test_already_installed_plugin_skipped(self) -> None:
        base = _spec("base")
        target = _spec("dashboard", required_plugins=["base"])
        registry = {"dashboard": target, "base": base}
        answers = {"_plugins": [{"name": "base"}]}
        result = resolve_dependencies(target, answers=answers, registry=registry)
        assert result.is_empty

    def test_constraint_versions_stripped(self) -> None:
        """``required_plugins=["base>=1.0"]`` resolves to ``"base"``
        in the registry — the version constraint is currently
        informational only, not enforced (#777 handles aegis-version
        constraints, not plugin-to-plugin)."""
        base = _spec("base")
        target = _spec("dashboard", required_plugins=["base>=1.0"])
        registry = {"dashboard": target, "base": base}
        result = resolve_dependencies(target, answers={}, registry=registry)
        assert [d.name for d in result.to_install] == ["base"]


class TestCycles:
    def test_direct_cycle_detected(self) -> None:
        a = _spec("a", required_plugins=["b"])
        b = _spec("b", required_plugins=["a"])
        registry = {"a": a, "b": b}
        with pytest.raises(CircularDependencyError) as exc:
            resolve_dependencies(a, answers={}, registry=registry)
        assert "a" in exc.value.cycle and "b" in exc.value.cycle

    def test_indirect_cycle_detected(self) -> None:
        a = _spec("a", required_plugins=["b"])
        b = _spec("b", required_plugins=["c"])
        c = _spec("c", required_plugins=["a"])
        registry = {"a": a, "b": b, "c": c}
        with pytest.raises(CircularDependencyError):
            resolve_dependencies(a, answers={}, registry=registry)


class TestFormatPlan:
    def test_empty_plan_is_empty_string(self) -> None:
        assert format_plan(ResolutionResult(), "scraper") == ""

    def test_grouped_by_kind(self) -> None:
        target = _spec("stripe", required_services=["auth"])
        registry = {
            "stripe": target,
            "auth": _spec("auth"),
        }
        plan = resolve_dependencies(target, answers={}, registry=registry)
        rendered = format_plan(plan, "stripe")
        assert "stripe" in rendered
        assert "auth" in rendered

    def test_components_render_before_services(self) -> None:
        """``Components: ...`` line must appear before ``Services: ...``
        in the rendered plan, regardless of the topological order in
        which deps were appended to ``to_install``. Stable ordering
        keeps the CLI output deterministic across runs."""
        # ``stripe`` requires ``auth`` (service) which requires
        # ``database`` (component). Topological order pushes database
        # into ``to_install`` first, so dict-iteration ordering would
        # have rendered ``Components`` before ``Services`` — but a
        # different dep tree could flip that. The explicit ordering in
        # ``format_plan`` guarantees it.
        database = _spec("database", kind=PluginKind.COMPONENT)
        auth = _spec("auth", required_components=["database"])
        stripe = _spec("stripe", required_services=["auth"])
        registry = {"database": database, "auth": auth, "stripe": stripe}

        plan = resolve_dependencies(stripe, answers={}, registry=registry)
        rendered = format_plan(plan, "stripe")
        components_idx = rendered.index("Components:")
        services_idx = rendered.index("Services:")
        assert components_idx < services_idx


class TestUnknownDependency:
    def test_unknown_required_service_raises(self) -> None:
        """A typo in ``required_services`` points at a name not in the
        registry. In-tree services are always populated, so the only
        way to hit this is a bad spec — fail loud."""
        target = _spec("stripe", required_services=["does_not_exist"])
        registry = {"stripe": target}
        with pytest.raises(UnknownDependencyError) as exc:
            resolve_dependencies(target, answers={}, registry=registry)
        assert "does_not_exist" in str(exc.value)
        assert "service" in str(exc.value)

    def test_unknown_required_component_raises(self) -> None:
        target = _spec("stripe", required_components=["does_not_exist"])
        registry = {"stripe": target}
        with pytest.raises(UnknownDependencyError) as exc:
            resolve_dependencies(target, answers={}, registry=registry)
        assert "does_not_exist" in str(exc.value)
        assert "component" in str(exc.value)

    def test_unknown_required_plugin_records_unresolved(self) -> None:
        """Plugin-kind misses still go to ``unresolved_plugins`` — the
        user can recover by ``pip install``-ing the missing package."""
        target = _spec("dashboard", required_plugins=["not_pip_installed"])
        registry = {"dashboard": target}
        result = resolve_dependencies(target, answers={}, registry=registry)
        assert result.unresolved_plugins == ["not_pip_installed"]
        assert not result.to_install


class TestAutoRequiresOnThePluginPath:
    """``auto_requires`` has to install what the option asked for.

    ``OptionSpec.auto_requires`` lets a bracket option pull in the
    components its value needs - ``ai[sqlite]`` uses it to add
    ``database[sqlite]``. ``compute_auto_requires`` had exactly one
    caller, the in-tree init path, so a plugin declaring it parsed the
    option, recorded it, rendered with it, and never installed what it
    required.
    """

    def _plugin_with_storage_option(self) -> PluginSpec:
        from aegis.core.option_spec import OptionMode, OptionSpec

        return _spec(
            "scraper",
            kind=PluginKind.SERVICE,
            options=[
                OptionSpec(
                    name="bodies",
                    mode=OptionMode.SINGLE,
                    choices=["column", "objects"],
                    default="column",
                    auto_requires=lambda v: ["storage"] if v == "objects" else [],
                )
            ],
        )

    def test_the_option_pulls_in_what_it_requires(self) -> None:
        result = resolve_dependencies(
            self._plugin_with_storage_option(),
            answers={},
            registry={"storage": _spec("storage", kind=PluginKind.COMPONENT)},
            parsed_options={"bodies": "objects"},
        )

        assert "storage" in [d.name for d in result.to_install]

    def test_the_default_value_requires_nothing(self) -> None:
        result = resolve_dependencies(
            self._plugin_with_storage_option(),
            answers={},
            registry={"storage": _spec("storage", kind=PluginKind.COMPONENT)},
            parsed_options={"bodies": "column"},
        )

        assert result.is_empty

    def test_an_already_installed_requirement_is_not_queued(self) -> None:
        result = resolve_dependencies(
            self._plugin_with_storage_option(),
            answers={"include_storage": True},
            registry={"storage": _spec("storage", kind=PluginKind.COMPONENT)},
            parsed_options={"bodies": "objects"},
        )

        assert result.is_empty

    def test_a_bracket_variant_wins_over_the_plain_component(self) -> None:
        """``{database, database[postgres]}`` installs the variant only,
        the rule ``_normalise_bracket_variants`` already encodes."""
        from aegis.core.option_spec import OptionMode, OptionSpec

        target = _spec(
            "records",
            options=[
                OptionSpec(
                    name="backend",
                    mode=OptionMode.SINGLE,
                    choices=["memory", "postgres"],
                    default="memory",
                    auto_requires=lambda v: (
                        ["database", f"database[{v}]"] if v != "memory" else []
                    ),
                )
            ],
        )

        result = resolve_dependencies(
            target,
            answers={},
            registry={"database": _spec("database", kind=PluginKind.COMPONENT)},
            parsed_options={"backend": "postgres"},
        )

        queued = [(d.name, d.variant) for d in result.to_install]
        assert queued == [("database", "database[postgres]")]
