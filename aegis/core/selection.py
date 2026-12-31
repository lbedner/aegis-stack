"""
What ``aegis init`` accepts: a selection checked and resolved into the
stack it builds, or the rules that block it.

``init``'s ``--components``/``--services`` callbacks and ``aegis menu``
run these same checks, so a selection the menu accepts is one ``init``
builds, and one it refuses ``init`` refuses for the same rule.
"""

import functools
import re
from collections.abc import Callable
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, ParamSpec, TypeVar

from ..constants import (
    AnswerKeys,
    ComponentNames,
    PostgresProviders,
    StorageBackends,
)
from ..i18n import t
from .catalog import (
    COMPONENTS,
    CORE_COMPONENTS,
    DEFAULT_PYTHON_VERSION,
    OLDER_AXES,
    SERVICES,
    SUPPORTED_PYTHON_VERSIONS,
    blueprints,
)
from .component_utils import (
    clean_component_names,
    extract_base_component_name,
    extract_base_service_name,
    extract_engine_info,
    restore_engine_info,
    split_bracket_list,
)
from .dependency_resolver import DependencyResolver
from .option_spec import (
    OptionSpec,
    compute_auto_requires,
    multi_values,
    parse_options,
    variant_answers,
)
from .service_resolver import ServiceResolver
from .stack_rules import (
    backend_database,
    embedder_rule,
    idle_inference_rule,
    inference_answers,
    inference_engine,
    local_engine_rule,
)


def _typed(name: str, axes: list[OptionSpec]) -> OptionSpec:
    """An older axis as ``init`` reads it (``template_generator``): one
    value in the brackets, its first axis's choice, where a Postgres
    provider stands alone for postgres (``database[neon]``)."""
    first = axes[0]
    choices = list(first.choices)
    if name == ComponentNames.DATABASE:
        choices += [p for p in PostgresProviders.ALL if p != PostgresProviders.DEFAULT]
    brings = backend_database if name == ComponentNames.SCHEDULER else None
    return replace(first, choices=choices, auto_requires=brings)


TYPED_AXES = {name: _typed(name, axes) for name, axes in OLDER_AXES.items()}


class SelectionError(ValueError):
    """A selection ``init`` refuses: every rule it breaks, and the
    components that would satisfy its services where that is the fault."""

    def __init__(self, rules: list[str], missing: list[str] | None = None) -> None:
        super().__init__("; ".join(rules))
        self.rules = rules
        self.missing = missing or []


P = ParamSpec("P")
R = TypeVar("R")


def _refusing(check: Callable[P, R]) -> Callable[P, R]:
    """A check whose parsers' ``ValueError`` (``redis[``) is a refusal."""

    @functools.wraps(check)
    def refuse(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return check(*args, **kwargs)
        except SelectionError:
            raise
        except ValueError as e:
            raise SelectionError([str(e)]) from None

    return refuse


RESERVED_NAMES = ("aegis", "aegis-stack")
NAME_LENGTH = 50


def project_name_rule(name: str) -> str | None:
    """The rule a project name breaks, if any."""
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_-]*", name):
        return t("validation.invalid_name")
    if name.lower() in RESERVED_NAMES:
        return t("validation.reserved_name", name=name)
    if len(name) > NAME_LENGTH:
        return t("validation.name_too_long")
    return None


def python_version_rule(version: str) -> str | None:
    """The rule a Python version breaks, if any."""
    if version in SUPPORTED_PYTHON_VERSIONS:
        return None
    return t(
        "validation.invalid_python",
        version=version,
        supported=", ".join(SUPPORTED_PYTHON_VERSIONS),
    )


def typed_options(spec: Any) -> list[OptionSpec]:
    """What a part's brackets take, as ``init`` reads them."""
    axis = TYPED_AXES.get(spec.name)
    return [axis] if axis else list(spec.options)


def typed(spec: Any) -> SimpleNamespace:
    """``spec`` with the options ``init`` reads of it (``typed_options``),
    for ``parse_options``, ``options_in`` and ``compute_auto_requires``."""
    return SimpleNamespace(
        name=spec.name,
        options=typed_options(spec),
        auto_requires=getattr(spec, "auto_requires", None),
    )


def _as_typed(component: str) -> SimpleNamespace:
    """A known component, as ``parse_options`` reads its brackets."""
    return typed(COMPONENTS[extract_base_component_name(component)])


def merged(components: list[str], extra: list[str]) -> list[str]:
    """``components``, then each of ``extra`` whose part is not among them
    yet: the first form of a part wins, so an explicit
    ``database[postgres]`` beats a plain ``database`` required of it."""
    have = {extract_base_component_name(c) for c in components}
    out = list(components)
    for component in extra:
        base = extract_base_component_name(component)
        if base not in have:
            out.append(component)
            have.add(base)
    return out


def _scheduler_rule(parsed: dict[str, dict]) -> str | None:
    """A persistent scheduler keeps its jobs in the stack's database, so
    their engines must match (``neon`` is postgres)."""
    by_part = {extract_base_component_name(c): p for c, p in parsed.items()}
    backend = by_part.get(ComponentNames.SCHEDULER, {}).get("backend")
    engine = by_part.get(ComponentNames.DATABASE, {}).get("engine")
    if engine == PostgresProviders.NEON:
        engine = StorageBackends.POSTGRES
    if backend in (None, StorageBackends.MEMORY) or engine in (None, backend):
        return None
    return t("add.scheduler_db_engine_mismatch", backend=backend, engine=engine)


@_refusing
def check_components(value: str) -> list[str]:
    """``--components`` as ``init`` builds them: each one known, its
    brackets ones it takes, no two in conflict, and everything they bring
    added. Raises ``SelectionError``."""
    selected = split_bracket_list(value)
    if any(not c for c in selected):
        raise SelectionError(["Empty component name is not allowed"])
    errors = DependencyResolver.validate_components(clean_component_names(selected))
    parsed: dict[str, dict] = {}
    for component in selected:
        if extract_base_component_name(component) in COMPONENTS:
            try:
                parsed[component] = parse_options(component, _as_typed(component))
            except ValueError as e:
                errors.append(str(e))
    if not errors and (rule := _scheduler_rule(parsed)):
        errors.append(rule)
    if not errors and (rule := idle_inference_rule(inference_answers(selected, []))):
        errors.append(rule)
    if errors:
        raise SelectionError(errors)
    brought = [
        extra
        for component, values in parsed.items()
        for extra in compute_auto_requires(_as_typed(component), values)
    ]
    selected = merged(selected, brought)
    resolved = DependencyResolver.resolve_dependencies(clean_component_names(selected))
    return restore_engine_info(resolved, selected)


def split_services(value: str) -> list[str]:
    """Split a ``--services`` value on its top-level commas, dropping empties."""
    return [service for service in split_bracket_list(value) if service]


@_refusing
def check_services(value: str) -> list[str]:
    """``--services`` as ``init`` takes them (empty entries dropped): each
    one known, its options ones it offers, and the services it needs
    beside it. Raises ``SelectionError``."""
    selected = split_services(value)
    unknown = [s for s in selected if extract_base_service_name(s) not in SERVICES]
    if unknown:
        raise SelectionError(
            [
                t("validation.unknown_services", names=", ".join(unknown)),
                f"Available services: {', '.join(SERVICES)}",
            ]
        )
    errors = ServiceResolver.validate_services(selected)
    if errors:
        raise SelectionError(errors)
    return selected


def _local_provider_rule(services: list[str], components: list[str]) -> str | None:
    """The AI service's local provider and the inference engine it needs
    (``stack_rules.local_engine_rule``)."""
    ai = next(
        (s for s in services if extract_base_service_name(s) == AnswerKeys.SERVICE_AI),
        None,
    )
    inference = next(
        (
            c
            for c in components
            if extract_base_component_name(c) == ComponentNames.INFERENCE
        ),
        None,
    )
    if ai is None or inference is None:
        return None
    chosen = parse_options(ai, SERVICES[AnswerKeys.SERVICE_AI])["providers"]
    return local_engine_rule(chosen, inference_engine(inference, chosen))


def _embedder_rule(services: list[str], components: list[str]) -> str | None:
    """``stack_rules.embedder_rule``, of what the brackets say."""
    for service in services:
        if extract_base_service_name(service) == AnswerKeys.SERVICE_AI:
            ai = variant_answers(service, SERVICES[AnswerKeys.SERVICE_AI])
            providers = multi_values(ai.get(AnswerKeys.AI_PROVIDERS))
            return embedder_rule(
                {
                    AnswerKeys.include_key(AnswerKeys.SERVICE_AI): True,
                    **ai,
                    **inference_answers(components, providers),
                }
            )
    return None


def _ai_database_rule(services: list[str], components: list[str]) -> str | None:
    """A persistent AI backend keeps its rows in the stack's one database,
    so their engines must match (neon is postgres)."""
    for service in services:
        if extract_base_service_name(service) != AnswerKeys.SERVICE_AI:
            continue
        backend = parse_options(service, SERVICES[AnswerKeys.SERVICE_AI])["backend"]
        if backend == StorageBackends.MEMORY:
            return None
        engines = {
            StorageBackends.POSTGRES
            if (engine := extract_engine_info(component)) == PostgresProviders.NEON
            else engine
            for component in components
            if extract_base_component_name(component) == ComponentNames.DATABASE
        }
        wrong = sorted(engine for engine in engines if engine and engine != backend)
        if not wrong:
            return None
        return t(
            "validation.ai_db_engine_mismatch",
            backend=backend,
            engine=", ".join(wrong),
        )
    return None


def stack_components(components: list[str] | None, services: list[str]) -> list[str]:
    """The components ``init`` builds for checked services. With
    ``--components`` given, every component a service needs must be among
    them (``SelectionError`` names the rule and what would satisfy it);
    without, the services bring theirs."""
    needed, _ = ServiceResolver.resolve_service_dependencies(services)
    if components is None:
        if rule := _ai_database_rule(services, needed):
            raise SelectionError([rule])
        return needed
    present = merged(components, CORE_COMPONENTS)
    errors = ServiceResolver.validate_service_component_compatibility(services, present)
    if rule := _local_provider_rule(services, present):
        errors.append(rule)
    # Of the stack as built: the service may bring what it embeds with.
    if rule := _embedder_rule(services, merged(present, needed)):
        errors.append(rule)
    if rule := _ai_database_rule(services, [*present, *needed]):
        errors.append(rule)
    if errors:
        have = {extract_base_component_name(c) for c in present}
        missing = [c for c in needed if extract_base_component_name(c) not in have]
        raise SelectionError(errors, sorted(missing))
    return merged(components, needed)


def build_replay_command(
    project_name: str,
    components: list[str],
    services: list[str],
    python_version: str | None = None,
) -> str:
    """The uvx one-liner that reproduces this exact stack non-interactively.

    Selections carry their bracket syntax (``scheduler[sqlite]``,
    ``auth[rbac]``, ``ai[memory,pydantic-ai,public,rag]``), so feeding them
    back through ``--components``/``--services`` re-resolves to the same
    project. CORE components ship in every project and are dropped, and
    the default Python version goes unnamed.
    """
    parts = [f"uvx aegis-stack init {project_name}"]
    # Name each part once, keeping its configured form: a list not built
    # by ``merged`` can hold database beside database[postgres].
    by_base: dict[str, str] = {}
    order: list[str] = []
    for comp in components:
        base = comp.split("[", 1)[0]
        if base in CORE_COMPONENTS:
            continue
        if base not in by_base:
            by_base[base] = comp
            order.append(base)
        elif "[" in comp and "[" not in by_base[base]:
            by_base[base] = comp
    non_core = [by_base[base] for base in order]
    # Quoted: bracket syntax is a glob pattern to zsh (and friends), so an
    # unquoted database[postgres] makes the shell error before uvx runs.
    if non_core:
        parts.append(f'--components "{",".join(non_core)}"')
    if services:
        parts.append(f'--services "{",".join(services)}"')
    if python_version and python_version != DEFAULT_PYTHON_VERSION:
        parts.append(f"--python-version {python_version}")
    parts.append("--no-interactive")
    return " ".join(parts)


def blueprint_rule(slug: str) -> str | None:
    """The rule a blueprint's name breaks, if any."""
    if slug in blueprints():
        return None
    return t("init.unknown_blueprint", name=slug, available=", ".join(blueprints()))


def blueprint_flags(slug: str) -> tuple[str | None, str | None]:
    """The components and services a blueprint stands for, as flags."""
    return blueprints()[slug]


def flags_given(
    components: str | None, services: str | None, blueprint: str | None
) -> tuple[str | None, str | None]:
    """The flags a selection stands for: a blueprint's, each replaced by
    the one given beside it."""
    if blueprint is None:
        return components, services
    own_components, own_services = blueprint_flags(blueprint)
    return components or own_components, services or own_services


def checked_selection(
    project_name: str,
    components: str | None,
    services: str | None,
    *,
    python_version: str | None = None,
    blueprint: str | None = None,
) -> tuple[list[str], list[str]]:
    """The components and services ``init`` builds for this selection,
    with every component it brings. A blueprint is the selection it stands
    for, and flags given beside it win. Raises ``SelectionError`` with
    what ``init`` refuses."""
    rules = [project_name_rule(project_name)]
    if python_version:
        rules.append(python_version_rule(python_version))
    if blueprint is not None:
        rules.append(blueprint_rule(blueprint))
    if broken := [rule for rule in rules if rule]:
        raise SelectionError(broken)
    components, services = flags_given(components, services, blueprint)
    checked = check_components(components) if components else None
    checked_services = check_services(services) if services else []
    if not checked_services:
        return checked or [], []
    return stack_components(checked, checked_services), checked_services


def init_command_for(
    project_name: str,
    components: str | None,
    services: str | None,
    *,
    python_version: str | None = None,
    blueprint: str | None = None,
) -> str:
    """The ``init`` command that builds this selection
    (``checked_selection``). Raises ``SelectionError`` with what ``init``
    refuses."""
    stack, checked_services = checked_selection(
        project_name,
        components,
        services,
        python_version=python_version,
        blueprint=blueprint,
    )
    return build_replay_command(project_name, stack, checked_services, python_version)
