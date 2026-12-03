"""
Forward plugin dependency resolution (#776).

When the user runs ``aegis add stripe``, stripe's spec may declare
``required_components=["database"]``, ``required_services=["auth"]``,
and ``required_plugins=["base"]``. Resolution walks those declarations
transitively and returns the ordered list of *missing* dependencies
the CLI must install before the target spec — plus any cycles or
unresolved external plugins surfaced as errors.

The reverse direction (what depends on X, used by ``aegis remove``)
lives in :mod:`aegis.core.plugin_compat`'s ``reverse_dependents``.

Design:

* The resolver is read-only — it never installs anything itself.
  The caller (``_install_plugin`` in ``aegis/commands/add.py``)
  decides whether to apply the plan, prompt the user, etc.
* "Missing" means "declared in ``required_*`` but not currently
  active in the project's ``.copier-answers.yml``." A spec that's
  already installed is silently skipped.
* External-plugin dependencies that aren't pip-installed surface
  as ``unresolved_plugins`` — the CLI tells the user to
  ``pip install aegis-stack-<name>`` and re-run. Auto-pip-install
  is intentionally out of scope: a network-side-effect from a
  ``configure`` verb is the wrong default.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from ...constants import AnswerKeys
from ..ai_service_parser import ai_delta, upgrade_inference
from ..component_utils import extract_base_component_name
from ..components import COMPONENTS, CORE_COMPONENTS
from ..option_spec import (
    compute_auto_requires,
    parse_options,
    variant_answers,
    variant_delta,
)
from ..service_resolver import _normalise_bracket_variants
from ..services import SERVICES
from .compat import _installed_plugins, _is_present, _plugin_name_only
from .discovery import discover_plugins
from .naming import dist_name
from .spec import PluginKind, PluginSpec


class CircularDependencyError(Exception):
    """A plugin's ``required_*`` chain cycles back to itself.

    Carries the cycle path so the CLI can show ``a → b → c → a`` rather
    than just naming the offending node.
    """

    def __init__(self, cycle: list[str]) -> None:
        self.cycle = cycle
        super().__init__(" → ".join(cycle))


class UnknownDependencyError(Exception):
    """A required service/component dep is not in the registry.

    In-tree services and components are always populated into the
    resolver registry, so a missing one indicates a typo or stale
    declaration on a spec — never a "user needs to pip install" case.
    Plugin-kind misses are tracked separately on
    ``ResolutionResult.unresolved_plugins`` so the CLI can tell the user
    which pip package to install.
    """


@dataclass(frozen=True)
class ResolvedDep:
    """One dependency the resolver wants the CLI to install.

    ``variant`` is the constraint as declared (``"auth[org]"``) and
    ``answers_delta`` the answers it changes on this project
    (``{"auth_level": "org"}``); both empty for a bare-name dep. When the
    base service is already installed the delta is an upgrade.
    """

    name: str
    kind: PluginKind
    spec: PluginSpec
    variant: str | None = None
    answers_delta: dict[str, Any] = field(default_factory=dict)


@dataclass
class ResolutionResult:
    """Output of :func:`resolve_dependencies`.

    ``to_install`` is the topologically-ordered list of deps the CLI
    should add *before* the target spec. ``unresolved_plugins`` lists
    plugin names declared as ``required_plugins`` that aren't currently
    discoverable (i.e. their pip package isn't installed) — the CLI
    surfaces those as errors so the user pip-installs them and retries.
    """

    to_install: list[ResolvedDep] = field(default_factory=list)
    unresolved_plugins: list[str] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not self.to_install and not self.unresolved_plugins


def _registry_view() -> dict[str, PluginSpec]:
    """Union of every spec the CLI knows about, keyed by name.

    Order: in-tree services + components first (deterministic), then
    discovered external plugins. ``discover_plugins`` already drops
    duplicates whose names collide with in-tree entries, so the dict
    write order doesn't shadow first-party specs.
    """
    out: dict[str, PluginSpec] = {}
    for spec in SERVICES.values():
        out[spec.name] = spec
    for spec in COMPONENTS.values():
        out[spec.name] = spec
    for spec in discover_plugins():
        out.setdefault(spec.name, spec)
    return out


def resolve_dependencies(
    target: PluginSpec,
    answers: dict[str, Any],
    registry: dict[str, PluginSpec] | None = None,
    parsed_options: dict[str, Any] | None = None,
) -> ResolutionResult:
    """Compute the install plan for ``target`` against the project.

    Args:
        target: The plugin / service / component being added.
        answers: The project's ``.copier-answers.yml`` dict — used to
            decide whether each dep is already installed.
        registry: Override the spec lookup for tests. Defaults to the
            union of ``SERVICES`` + ``COMPONENTS`` + ``discover_plugins()``.
        parsed_options: The target's bracket options as typed, if any.
            An option's ``auto_requires`` names the components its value
            needs (``ai[sqlite]`` requires ``database[sqlite]``), and
            those join the target's ``required_components`` for this
            resolution. Applied here rather than in the caller so the
            rule lives with the walk that acts on it.

    Returns:
        :class:`ResolutionResult` with deps in topological order
        (deepest dep first, then its parents, then ``target`` is
        implicitly last — the caller installs ``target`` after working
        through ``to_install``).

    Raises:
        :class:`CircularDependencyError` when the dependency chain
        cycles. The cycle path is on the exception for the CLI to
        render.
    """
    reg = registry if registry is not None else _registry_view()
    plugins_present = _installed_plugins(answers)

    result = ResolutionResult()
    visited_globally: set[str] = set()
    # ``stack`` tracks the active recursion path so a back-edge during
    # DFS can be detected as a cycle (regular ``visited`` only catches
    # already-fully-resolved nodes, which is the correct DFS pattern).
    stack: list[str] = []

    def visit(spec: PluginSpec, parsed: dict[str, Any] | None = None) -> None:
        if spec.name in stack:
            cycle_start = stack.index(spec.name)
            raise CircularDependencyError(stack[cycle_start:] + [spec.name])
        if spec.name in visited_globally:
            return
        stack.append(spec.name)

        # Walk all three dependency lists. Components and services are
        # in-tree specs (always in the registry). Plugins may be
        # external — if not yet pip-installed they go to
        # ``unresolved_plugins`` and the resolver continues with the
        # rest (the CLI summarises everything at once).
        required_components = set(spec.required_components)
        if parsed:
            # What the chosen option values require, merged with what the
            # spec declares outright. ``_normalise_bracket_variants``
            # drops plain ``database`` when ``database[postgres]`` is
            # present, rather than installing the base and then upgrading.
            brought = set(compute_auto_requires(spec, parsed))
            if spec.name != target.name:
                # A required service keeps the components the project
                # has, as ``add-service`` does; only the target's own
                # brackets ask to change one.
                brought = set(_lacking(brought, answers, plugins_present))
            required_components = _normalise_bracket_variants(
                required_components | brought
            )
        for dep_constraint in sorted(required_components):
            _resolve_one(
                dep_constraint,
                "component",
                reg,
                plugins_present,
                answers,
                result,
                visit,
            )
        for dep_constraint in spec.required_services:
            _resolve_one(
                dep_constraint, "service", reg, plugins_present, answers, result, visit
            )
        for dep_constraint in spec.required_plugins:
            _resolve_one(
                dep_constraint, "plugin", reg, plugins_present, answers, result, visit
            )

        stack.pop()
        visited_globally.add(spec.name)

    # ``target`` itself is intentionally NOT added to ``to_install``;
    # the caller already knows it's installing the target. We seed the
    # walk through ``visit(target)`` so the target's deps are explored
    # but the target is never re-added.
    visit(target, parsed_options)
    return result


def _resolve_one(
    dep_constraint: str,
    kind_hint: str,
    registry: dict[str, PluginSpec],
    plugins_present: set[str],
    answers: dict[str, Any],
    result: ResolutionResult,
    recurse: Any,
) -> None:
    """Process one entry from ``required_*``.

    Strips any version-constraint suffix (``"auth>=1.0"`` → ``"auth"``);
    the registry keys on the base name, so the bracket variant
    (``"auth[org]"``) is kept aside and compared against the project's
    answers through the spec's options. Decides whether the dep is:

    * already installed at a level that satisfies the request (skip),
    * installed below the requested level (queue an upgrade carrying the
      answers delta),
    * known to the registry but missing from the project (queue for
      install with the delta, and recurse for transitive deps),
    * a plugin name we have no spec for (record as unresolved and
      stop — can't recurse without a spec).
    """
    requested = _plugin_name_only(dep_constraint)
    dep_name = extract_base_component_name(requested)
    variant = requested if requested != dep_name else None
    spec = registry.get(dep_name)

    if _is_present(dep_name, answers, plugins_present) or dep_name in CORE_COMPONENTS:
        # Installed: a bracket request is met only if the project's
        # answers already satisfy it; otherwise this is an upgrade.
        if spec is None or variant is None:
            return
        delta = variant_delta(requested, spec, answers)
        if not delta:
            return
        if dep_name == AnswerKeys.SERVICE_AI:
            planned = _planned(answers, result)
            delta = ai_delta(requested, delta, planned)
            brought = upgrade_inference(requested, delta, planned)
            for component in _lacking(brought, answers, plugins_present):
                _resolve_one(
                    component,
                    "component",
                    registry,
                    plugins_present,
                    answers,
                    result,
                    recurse,
                )
    else:
        if spec is None:
            # Plugin-kind misses are recoverable: tell the user to pip
            # install the package and re-run. Service/component misses are
            # not — those specs are seeded from in-tree registries that are
            # always present, so a miss is a typo or stale declaration on
            # the parent spec. Fail loud rather than silently no-op.
            if kind_hint == "plugin":
                if dep_name not in result.unresolved_plugins:
                    result.unresolved_plugins.append(dep_name)
                return
            raise UnknownDependencyError(
                f"required {kind_hint} {dep_name!r} declared on a plugin "
                f"spec is not in the registry (typo or stale declaration?)"
            )
        # Recurse first so deepest-first ordering is preserved. A fresh
        # install applies what the brackets name; nothing to compare.
        # A service's brackets bring what their values need, as
        # ``add-service`` would; a component's are its options alone.
        of_service = variant and spec.kind == PluginKind.SERVICE
        recurse(spec, parse_options(requested, spec) if of_service else None)
        delta = variant_answers(requested, spec) if variant else {}
        if variant and dep_name == AnswerKeys.SERVICE_AI:
            delta = ai_delta(requested, delta, _planned(answers, result))

    if spec is None or any(d.name == dep_name for d in result.to_install):
        return
    result.to_install.append(
        ResolvedDep(
            name=dep_name,
            kind=spec.kind,
            spec=spec,
            variant=variant,
            answers_delta=delta,
        )
    )


def _planned(answers: dict[str, Any], result: ResolutionResult) -> dict[str, Any]:
    """``answers`` as the plan so far leaves them: what is asked of a
    service is judged against the components the same plan brings or
    changes, not the project's alone."""
    planned = dict(answers)
    for dep in result.to_install:
        planned |= {AnswerKeys.include_key(dep.name): True, **dep.answers_delta}
    return planned


def _lacking(
    components: Iterable[str], answers: dict[str, Any], plugins_present: set[str]
) -> list[str]:
    """Those of ``components`` the project does not have: one it has
    stays as it is, as ``add-service`` leaves it."""
    return [
        component
        for component in components
        if not _is_present(
            extract_base_component_name(component), answers, plugins_present
        )
    ]


def format_plan(result: ResolutionResult, target_name: str) -> str:
    """Render a human-readable plan summary for the CLI to print.

    Empty plan returns an empty string. Otherwise output groups deps by
    kind and prints them in a stable ``Components → Services`` order so
    the rendered text is deterministic across resolutions. External
    plugins surface inside their declared kind (a plugin shipping a
    service spec lands under ``Services``); the bottom ``Missing pip
    packages`` line is reserved for plugin specs that aren't installed.
    """
    if result.is_empty:
        return ""

    lines: list[str] = [f"Installing {target_name!r} requires:"]
    by_kind: dict[PluginKind, list[str]] = {}
    for dep in result.to_install:
        by_kind.setdefault(dep.kind, []).append(dep.variant or dep.name)

    for kind in (PluginKind.COMPONENT, PluginKind.SERVICE):
        names = by_kind.get(kind)
        if names:
            label = kind.value.capitalize() + "s"
            lines.append(f"   {label}: {', '.join(names)}")

    if result.unresolved_plugins:
        lines.append(
            "   Missing pip packages: "
            + ", ".join(dist_name(n) for n in result.unresolved_plugins)
        )

    return "\n".join(lines)


def filter_installable(items: Iterable[ResolvedDep]) -> list[ResolvedDep]:
    """Filter to deps the caller can actually install via ManualUpdater.

    Today every spec the resolver returns is in-registry (since the
    out-of-registry path goes to ``unresolved_plugins``), so this is
    a passthrough — kept as an explicit hook for #780 (security
    validation) and #777 (version-compat) to layer in extra filtering
    without changing call sites.
    """
    return list(items)
