"""The process a person waits on is never the most throttled one.

A compose ``cpus`` limit is a freeze, not a slowdown: the kernel stops the
process once its share of each 100ms period is spent. The webserver is the
only interactive process in a generated stack and a single event loop -
every page, every htmx fragment, the Overseer and every streamed token run
on it - so a ceiling it hits shows up as the whole app stalling at once.
Measured on a running stack at ``cpus: '0.5'``: throttled in 11.8% of
periods, 83 seconds frozen, while ``worker-system`` at 1.0 stalled 6 times.
"""

from __future__ import annotations

import re
from typing import Any

import pytest

from tests.core._compose import compose

# Everything that runs in the background rather than for a waiting person.
BACKGROUND = ("scheduler", "worker-system", "worker-load-test")
DEFAULT = re.compile(r"\$\{[A-Z_]+:-([^}]+)\}")
# Measured on a running taskiq worker (PSS): the supervisor, forkserver and
# resource tracker cost about 90 MiB once per container, and each worker
# process about 95 MiB, almost all of it its own.
FIXED_MIB = 90
PER_PROCESS_MIB = 95
WORKERS = ("worker-system", "worker-load-test")


def _compose(**overrides: Any) -> dict[str, Any]:
    parts = {f"include_{name}": True for name in ("worker", "scheduler", "redis")}
    return compose(**parts | overrides)


def _given(raw: object) -> str:
    """A compose value as a stack gets it when nothing overrides it."""
    match = DEFAULT.search(str(raw))
    return match.group(1) if match else str(raw)


def _limits(service: dict[str, Any]) -> dict[str, Any]:
    return service["deploy"]["resources"]["limits"]


# Finance sizes the system worker up.
@pytest.mark.parametrize("finance", [False, True])
def test_no_background_container_outranks_the_webserver(finance: bool) -> None:
    services = _compose(include_finance=finance, include_database=finance)["services"]
    cpus = {n: float(_given(_limits(services[n])["cpus"])) for n in BACKGROUND}
    webserver = float(_given(_limits(services["webserver"])["cpus"]))
    assert {name: n for name, n in cpus.items() if n > webserver} == {}


def test_the_webserver_limit_can_be_raised_without_editing_compose() -> None:
    assert DEFAULT.search(_limits(_compose()["services"]["webserver"])["cpus"])


def _processes(service: dict[str, Any]) -> int:
    for item in service.get("environment", []):
        name, _, value = str(item).partition("=")
        if name == "WORKER_PROCESSES":
            return int(_given(value))
    return 1  # arq: one process per container


def _memory_mib(service: dict[str, Any]) -> int:
    raw = _given(_limits(service)["memory"])
    return int(raw[:-1]) * {"M": 1, "G": 1024}[raw[-1].upper()]


@pytest.mark.parametrize("backend", ["arq", "taskiq", "dramatiq"])
@pytest.mark.parametrize("finance", [False, True])
def test_a_workers_processes_fit_its_memory(backend: str, finance: bool) -> None:
    """Outside dev a worker starts every process it is told to, each about
    95 MiB on top of what the container costs once: past the limit the
    kernel kills it as it fills up, and ``restart`` makes that a loop."""
    overrides: dict[str, Any] = {"worker_backend": backend}
    if finance:
        overrides |= {"include_finance": True, "include_database": True}
    services = _compose(**overrides)["services"]
    for name in WORKERS:
        if name not in services:
            continue
        processes = _processes(services[name])
        need = FIXED_MIB + PER_PROCESS_MIB * processes
        assert need <= _memory_mib(services[name]), (
            f"{name}: {processes} processes need about {need} MiB, "
            f"over its {_memory_mib(services[name])} MiB limit"
        )


@pytest.mark.parametrize(
    ("answers", "service", "mib"),
    [
        ({}, "webserver", 768),
        # The knowledge base's one writer: it holds Chroma and the model that
        # embeds, unless a server embeds for it.
        ({"ai_rag": True}, "webserver", 1536),
        ({"ai_rag": True}, "worker-system", 2048),
        ({"ai_rag": True, "ai_rag_embed_server": True}, "webserver", 768),
        ({"ai_rag": True, "ai_rag_embed_server": True}, "worker-system", 256),
        ({}, "redis", 128),
        ({"include_ingress": True}, "traefik", 128),
    ],
)
def test_a_container_gets_the_memory_its_job_takes(
    answers: dict[str, Any], service: str, mib: int
) -> None:
    """And holds none in reserve: on a small server that ran the rest out."""
    given = _compose(include_observability=True, **answers)["services"][service]
    assert _memory_mib(given) == mib
    assert "reservations" not in given["deploy"]["resources"]
