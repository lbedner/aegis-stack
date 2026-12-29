"""The deploy component: the socket proxy, and the history kept in a database.

The proxy is the one container that mounts the Docker socket. It answers what
Overseer reads, over a Unix socket in a shared volume, so it has no network.
"""

import re
from pathlib import Path
from typing import Any

import pytest

from aegis.constants import AnswerKeys, ComponentNames
from aegis.core.components import COMPONENTS, OFFSITE_FILES
from aegis.core.migration_generator import (
    get_services_needing_migrations,
)
from aegis.core.stack_rules import component_option_answers
from tests.core._compose import app_services, compose, render
from tests.core.conftest import init_answers, left_by_init

PROXY = "socket-proxy"
HISTORY = {
    path
    for path in COMPONENTS[ComponentNames.DEPLOY].files.extras[AnswerKeys.DATABASE]
    if path not in OFFSITE_FILES
}


def _proxy(**answers: Any) -> dict[str, Any]:
    return compose(include_deploy=True, **answers)["services"][PROXY]


def _allows(proxy: dict[str, Any], verb: str, path: str) -> bool:
    """As the proxy reads its flags: each a pattern the whole path matches."""
    flags = dict(each.split("=", 1) for each in proxy["command"] if "=" in each)
    allowed = flags.get(f"-allow{verb}")
    return allowed is not None and bool(re.fullmatch(allowed, path))


def test_what_init_is_told() -> None:
    compose = {AnswerKeys.DEPLOY_TARGET: "compose"}
    for asked in ("deploy", "deploy[compose]"):
        assert component_option_answers(asked) == compose
        found = init_answers(asked)
        assert {**compose, AnswerKeys.DEPLOY: "yes"}.items() <= found.items()
        assert found["docker_services"][-1] == PROXY
    assert init_answers()[AnswerKeys.DEPLOY] == "no"
    with pytest.raises(ValueError):
        component_option_answers("deploy[kubernetes]")


class TestTheProxy:
    def test_it_comes_with_the_component(self) -> None:
        without = compose()
        assert PROXY not in without["services"]
        assert "docker-proxy" not in (without.get("volumes") or {})

    def test_it_alone_mounts_the_docker_socket(self) -> None:
        services = compose(include_deploy=True)["services"]
        assert [
            name
            for name, service in services.items()
            for mount in service.get("volumes", [])
            if str(mount).startswith("/var/run/docker.sock:")
        ] == [PROXY]

    def test_it_has_no_network_and_no_privileges(self) -> None:
        proxy = _proxy()
        assert proxy["network_mode"] == "none"
        assert proxy["read_only"] is True
        assert proxy["cap_drop"] == ["ALL"]
        assert set(proxy["profiles"]) == {"dev", "prod"}

    @pytest.mark.parametrize("version", ["", "/v1.47"])
    @pytest.mark.parametrize(
        ("verb", "path", "allowed"),
        [
            ("GET", "/containers/json", True),
            ("GET", "/containers/demo-webserver-1/stats", True),
            ("GET", "/containers/demo-webserver-1/logs", True),
            ("GET", "/info", True),
            ("GET", "/system/df", True),
            # A container that ran out of memory. No Env in it.
            ("GET", "/events", True),
            # Inspect returns the whole Env of any container on the host, and
            # the proxy cannot tell whose it is.
            ("GET", "/containers/demo-webserver-1/json", False),
            ("GET", "/containers/demo-webserver-1/export", False),
            ("GET", "/containers/demo-webserver-1/archive", False),
            ("GET", "/containers/demo-webserver-1/top", False),
            ("GET", "/containers/a/../../images/json", False),
            ("GET", "/images/json", False),
            ("GET", "/volumes", False),
            ("GET", "/secrets", False),
            # Overseer's Restart, and nothing else that changes one.
            ("POST", "/containers/demo-redis-1/restart", True),
            ("POST", "/containers/demo-redis-1/restart/x", False),
            ("POST", "/containers/demo-redis-1/stop", False),
            ("POST", "/containers/demo-redis-1/kill", False),
            ("POST", "/containers/demo-redis-1/exec", False),
            ("POST", "/containers/create", False),
            ("POST", "/images/create", False),
        ],
    )
    def test_what_it_answers(
        self, version: str, verb: str, path: str, allowed: bool
    ) -> None:
        # The same with sign-in and without: auth makes Restart an admin's,
        # and without it Overseer is open, Restart included.
        for auth in (True, False):
            assert _allows(_proxy(include_auth=auth), verb, version + path) is allowed

    def test_no_other_verb_is_open(self) -> None:
        opened = {a.split("=")[0] for a in _proxy()["command"] if "-allow" in a}
        assert opened == {"-allowGET", "-allowPOST", "-allowhealthcheck"}

    def test_every_app_container_reaches_it(self) -> None:
        stack = compose(include_deploy=True, include_worker=True, include_redis=True)
        services = app_services(stack)
        assert "worker-system" in services
        assert all(
            "docker-proxy:/var/run/docker-proxy" in each["volumes"]
            for each in services.values()
        )
        assert "docker-proxy" in stack["volumes"]
        socket = "-proxysocketendpoint=/var/run/docker-proxy/docker.sock"
        assert socket in stack["services"][PROXY]["command"]


def test_the_image_is_labelled_with_its_build() -> None:
    """Read from a label, as inspect is refused: ``aegis deploy`` puts
    ``BUILD_ID`` in the server's ``.env``, and compose passes it on."""
    assert "BUILD_ID=${BUILD_ID:-dev}" in compose()["x-app"]["build"]["args"]
    dockerfile = render("Dockerfile.jinja")
    assert "ARG BUILD_ID=dev" in dockerfile
    assert 'org.opencontainers.image.revision="${BUILD_ID}"' in dockerfile


class TestItsHistory:
    """A table, so only where there is a database; containers and logs work
    without one."""

    @pytest.mark.parametrize("database", [True, False])
    def test_it_is_migrated_with_a_database(self, database: bool) -> None:
        answers = init_answers(*["database"] * database, "deploy")
        assert ("deploy" in get_services_needing_migrations(answers)) is database

    @pytest.mark.parametrize(
        ("components", "kept"),
        [
            (("database", "scheduler", "deploy"), HISTORY | set(OFFSITE_FILES)),
            # The nightly off-site copy sends the scheduler's backup, and
            # records it in the database.
            (("database", "deploy"), HISTORY),
            (("scheduler", "deploy"), set()),
            # A database alone does not bring it (#1412).
            (("database",), set()),
        ],
    )
    def test_the_files_init_leaves(
        self, tmp_path: Path, components: tuple[str, ...], kept: set[str]
    ) -> None:
        every = HISTORY | set(OFFSITE_FILES)
        assert left_by_init(tmp_path, every, *components) == kept
