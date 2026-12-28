"""The ingress component: registered, and in a project's files only where the
project has it."""

import pytest

from aegis.constants import AnswerKeys, ComponentNames
from aegis.core.component_files import get_template_path
from aegis.core.components import COMPONENTS, ComponentType
from aegis.core.dependency_resolver import DependencyResolver
from aegis.core.post_gen_tasks import get_component_file_mapping
from tests.core._compose import render

PROJECT = "{{ project_slug }}"
CARDS = "app/components/frontend/dashboard"


def test_it_is_registered() -> None:
    spec = COMPONENTS[ComponentNames.INGRESS]
    assert spec.type == ComponentType.INFRASTRUCTURE
    assert "Traefik" in spec.description
    assert spec.docker_services == ["traefik"]
    assert AnswerKeys.include_key("ingress") == AnswerKeys.INGRESS == "include_ingress"


def test_it_is_asked_for_once_what_sits_behind_it_is_chosen() -> None:
    order = ComponentNames.INFRASTRUCTURE_ORDER
    data = ("WORKER", "SCHEDULER", "DATABASE", "REDIS", "STORAGE")
    behind = [getattr(ComponentNames, name) for name in data]
    assert order.index(ComponentNames.INGRESS) > max(map(order.index, behind))


def test_it_brings_no_other_component() -> None:
    """The backend is recommended, which adds nothing by itself."""
    assert "backend" in COMPONENTS["ingress"].recommends
    assert DependencyResolver.resolve_dependencies(["ingress"]) == ["ingress"]


def test_a_project_without_it_drops_its_files() -> None:
    owned = get_component_file_mapping()["ingress"]
    dashboard = [f"{CARDS}/cards/ingress_card.py", f"{CARDS}/modals/ingress_modal.py"]
    assert {"traefik", *dashboard} <= set(owned)
    assert all((get_template_path() / PROJECT / path).exists() for path in owned)


@pytest.mark.parametrize(
    ("path", "texts"),
    [
        (
            "docker-compose.yml.jinja",
            [
                "  traefik:\n",
                "image: traefik:v3",
                "/var/run/docker.sock",
                "./traefik/traefik.yml",
                "traefik.enable=true",
                "traefik.http.routers.webserver",
                "traefik.http.services.webserver",
            ],
        ),
        (
            "app/core/config.py.jinja",
            [
                "TRAEFIK_API_URL:",
                "TRAEFIK_API_URL_LOCAL:",
                "def traefik_api_url_effective(",
            ],
        ),
        (".env.example.jinja", ["TRAEFIK_API_URL"]),
        (
            "app/components/backend/startup/component_health.py.jinja",
            ["register_health_check(ComponentName.INGRESS, check_ingress_health)"],
        ),
        (f"{CARDS}/cards/__init__.py.jinja", ["import IngressCard", '"IngressCard"']),
        (
            f"{CARDS}/modals/__init__.py.jinja",
            ["import IngressDetailDialog", '"IngressDetailDialog"'],
        ),
        (
            f"{CARDS}/modal_registry.py.jinja",
            ["ComponentName.INGRESS: IngressDetailDialog"],
        ),
        (
            "app/components/frontend/overseer/cards.py.jinja",
            ["component_name == ComponentName.INGRESS"],
        ),
    ],
)
def test_only_a_project_with_it_has_it_in(path: str, texts: list[str]) -> None:
    having, without = (render(path, include_ingress=on) for on in (True, False))
    assert [t for t in texts if t not in having] == []
    assert [t for t in texts if t in without] == []


def test_its_health_is_read_from_traefik() -> None:
    health = render("app/services/system/health_ingress.py.jinja", include_ingress=True)
    for path in ("/api/http/routers", "/api/http/services", "/api/entrypoints"):
        assert path in health


def test_certificates_come_with_tls_alone() -> None:
    tls = {"include_ingress": True, "ingress_tls": True}
    for path, text in (
        ("traefik/traefik.yml.jinja", "certificatesResolvers:"),
        ("docker-compose.yml.jinja", "traefik-letsencrypt:"),
    ):
        assert text in render(path, **tls)
        assert text not in render(path, include_ingress=True)
    assert "entryPoints:" in render("traefik/traefik.yml.jinja", **tls)
