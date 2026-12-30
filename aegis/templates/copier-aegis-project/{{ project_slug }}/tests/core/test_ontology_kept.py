"""One system model for every process: built once in the webserver, off the
loop, and kept in Redis for the workers, whose own would import the app
(``ontology.system``, ``ontology.shared``)."""

import asyncio
import threading

import pytest

from app.core.cache import CacheService
from app.core.ontology import SystemModel, shared
from app.core.ontology import system as ontology_system
from app.services.system import service_parts
from tests._ontology import model_of, registered


def _partial() -> SystemModel:
    return model_of().model_copy(update={"partial": True})


async def test_a_warmed_model_is_built_once_off_the_loop_for_whoever_asks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The webserver warms the model once its parts have registered: it
    does not wait for the build, and the first to ask gets that build, not
    a second."""
    built: list[str] = []
    started, release = threading.Event(), threading.Event()

    def build(app: object = None) -> SystemModel:
        started.set()
        release.wait(5)
        built.append(threading.current_thread().name)
        return model_of()

    monkeypatch.setattr(ontology_system, "_kept", None)
    monkeypatch.setattr(ontology_system, "system_model", build)
    monkeypatch.setattr(service_parts, "report", lambda: None)

    await ontology_system.warm()
    assert built == []  # not waited on
    assert await asyncio.to_thread(started.wait, 5)  # with nobody asking
    release.set()
    model = await asyncio.to_thread(ontology_system.current)

    assert len(built) == 1 and ontology_system.current() is model
    assert built[0] != threading.current_thread().name  # off the loop


async def test_the_parts_report_is_read_after_the_warmed_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The parts report (a zoomed map, the ``ontology`` tool's findings)
    reads the same source as the model, every module cold: seconds a first
    request would wait on. The warm-up reads it next, off the loop, from
    the modules the model build already parsed."""
    done: list[tuple[str, str]] = []
    model = _partial()  # kept for no other process
    monkeypatch.setattr(ontology_system, "_kept", None)
    monkeypatch.setattr(
        ontology_system,
        "system_model",
        lambda app=None: done.append(("model", "")) or model,
    )
    monkeypatch.setattr(
        service_parts,
        "report",
        lambda: done.append(("report", threading.current_thread().name)),
    )

    await ontology_system._build()

    assert [step for step, _ in done] == ["model", "report"]
    assert done[1][1] != threading.current_thread().name  # off the loop


class _Redis(CacheService):
    """The shared cache as Redis is to the processes: what one keeps, the
    others read."""

    backend_name = "redis"


@pytest.fixture
def kept_in(monkeypatch: pytest.MonkeyPatch) -> CacheService:
    """The shared cache, empty, with nothing built in this process."""
    cache = _Redis()
    monkeypatch.setattr(shared, "get_cache", lambda: cache)
    monkeypatch.setattr(ontology_system, "_kept", None)
    return cache


async def test_a_worker_reads_the_whole_model_the_webserver_kept(
    kept_in: CacheService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Built, the model imports the whole app (every route, every job):
    a worker takes the webserver's, whole, rather than build its own."""
    whole = model_of()
    await shared.keep(whole)
    built: list[object] = []
    monkeypatch.setattr(ontology_system, "system_model", built.append)
    registered(monkeypatch, webserver=False)

    assert await shared.twin() == whole
    assert built == []


async def test_a_partial_model_is_never_kept_and_one_not_kept_is_built(
    kept_in: CacheService, monkeypatch: pytest.MonkeyPatch
) -> None:
    partial = _partial()
    await shared.keep(partial)
    monkeypatch.setattr(ontology_system, "system_model", lambda: partial)
    registered(monkeypatch, webserver=False)

    assert await kept_in.get(shared.KEY) is None
    assert await shared.twin() is partial


async def test_without_redis_nothing_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    """The cache is the process's own: a copy there serves no other."""
    cache = CacheService()
    monkeypatch.setattr(shared, "get_cache", lambda: cache)

    await shared.keep(model_of())

    assert await cache.get(shared.KEY) is None


async def test_the_webserver_builds_its_own_never_the_one_kept(
    kept_in: CacheService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What was kept is the last build's: the webserver's code may be newer."""
    new = model_of()
    await shared.keep(model_of())
    monkeypatch.setattr(ontology_system, "system_model", lambda: new)
    registered(monkeypatch, webserver=True)

    assert await shared.twin() is new
