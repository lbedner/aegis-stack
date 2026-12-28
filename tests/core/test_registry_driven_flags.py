"""The registries give each optional component and service its flag.

``get_template_context`` ("yes"/"no") and ``derive_include_flags`` (Copier's
bools) both loop over COMPONENTS and SERVICES. A throwaway spec registered
here has to flow through both; if it does not, a hand-written list of flags
has crept back in.

copier.yml and .copier-answers.yml.jinja are static files Copier reads, so
they stay hand-written.
"""

import pytest

from aegis.constants import AnswerKeys
from aegis.core.components import COMPONENTS, ComponentSpec, ComponentType
from aegis.core.copier_manager import derive_include_flags
from aegis.core.services import SERVICES, ServiceSpec
from aegis.core.template_generator import TemplateGenerator

COMPONENT, SERVICE = "faketestcomp", "faketestsvc"


@pytest.fixture
def _throwaway_specs(monkeypatch: pytest.MonkeyPatch) -> None:
    kind = ComponentType.INFRASTRUCTURE
    component = ComponentSpec(name=COMPONENT, type=kind, description="Throwaway")
    monkeypatch.setitem(COMPONENTS, COMPONENT, component)
    service = ServiceSpec(name=SERVICE, description="Throwaway")
    monkeypatch.setitem(SERVICES, SERVICE, service)


def _flags(*on: str) -> dict[str, bool]:
    """A flag for all but the core components, true for those ``on``."""
    core = [n for n, spec in COMPONENTS.items() if spec.type == ComponentType.CORE]
    assert core == ["backend", "frontend"]
    names = [*COMPONENTS, *SERVICES]
    return {AnswerKeys.include_key(n): n in on for n in names if n not in core}


@pytest.mark.parametrize(
    ("components", "services", "on"),
    [
        ([], [], []),
        (["redis"], [], ["redis"]),
        ([COMPONENT], [], [COMPONENT]),
        ([], [SERVICE], [SERVICE]),
        # Named with their options.
        (["worker[dramatiq]", "scheduler[sqlite]"], [], ["worker", "scheduler"]),
        ([], ["auth[rbac]"], ["auth"]),
    ],
)
@pytest.mark.usefixtures("_throwaway_specs")
def test_a_flag_is_on_for_what_is_selected_alone(
    components: list[str], services: list[str], on: list[str]
) -> None:
    context = TemplateGenerator(
        "t", selected_components=components, selected_services=services
    ).get_template_context()
    flags = _flags(*on)
    said = {key: "yes" if flag else "no" for key, flag in flags.items()}
    assert {key: context.get(key) for key in flags} == said
    assert derive_include_flags(context) == flags


def test_a_flag_the_context_lacks_is_off() -> None:
    assert derive_include_flags({}) == _flags()
