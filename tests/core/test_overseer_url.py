"""Where a project's Overseer answers: the htmx one when the project has it,
the Flet dashboard otherwise, on the port ``make serve`` will take."""

import re
import shutil
import socket
from pathlib import Path

import pytest

from aegis.core.components import COMPONENTS
from aegis.core.overseer_url import local_overseer_url, overseer_path
from tests.core._templates import PROJECT

RESOLVER = PROJECT / "scripts/resolve_ports.py"


def _project(tmp_path: Path, *, htmx: bool) -> Path:
    (tmp_path / "scripts").mkdir()
    shutil.copy(RESOLVER, tmp_path / "scripts/resolve_ports.py")
    if htmx:
        (tmp_path / COMPONENTS["htmx"].marker_path).mkdir(parents=True)
    return tmp_path


@pytest.mark.parametrize(
    ("htmx", "path"), [(True, "/overseer"), (False, "/dashboard/")]
)
def test_the_page_it_opens(tmp_path: Path, htmx: bool, path: str) -> None:
    assert overseer_path(_project(tmp_path, htmx=htmx)) == path


def test_the_local_url_skips_a_port_already_taken(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """By the project's own rule (``resolve_ports``), from its base."""
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        monkeypatch.setenv("WEBSERVER_PORT_BASE", str(port))
        url = local_overseer_url(_project(tmp_path, htmx=True))
    found = re.fullmatch(r"http://localhost:(\d+)/overseer", url)
    assert found and int(found[1]) > port


def test_the_local_url_keeps_the_port_the_last_run_published(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stack already served beside another one keeps its port
    (``.env.ports``), so the link names the port ``make serve`` keeps."""
    monkeypatch.delenv("WEBSERVER_PORT_BASE", raising=False)
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    project = _project(tmp_path, htmx=True)
    (project / ".env.ports").write_text(f"WEBSERVER_HOST_PORT={port}\n")
    assert local_overseer_url(project) == f"http://localhost:{port}/overseer"


def test_a_project_from_before_the_shared_rule_still_gets_a_port(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An older project's resolver names no ``webserver_port``: its base,
    or the next free port after it, as that resolver finds one."""
    monkeypatch.setenv("WEBSERVER_PORT_BASE", "8123")
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts/resolve_ports.py").write_text(
        "def _find_free_port(start):\n    return start + 1\n"
    )
    assert local_overseer_url(tmp_path) == "http://localhost:8124/dashboard/"


def test_a_link_never_fails_what_was_built(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A resolver that finds no free port says so when the stack is served;
    the link printed after a build names the base."""
    monkeypatch.setenv("WEBSERVER_PORT_BASE", "8123")
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts/resolve_ports.py").write_text(
        "def webserver_port():\n    raise RuntimeError('no free port')\n"
    )
    assert local_overseer_url(tmp_path) == "http://localhost:8123/dashboard/"
