"""What each part of the app costs the webserver to load (``load_cost``):
each one loaded alone in a fresh Python on top of the app's core, measured
by one process of many in the background, kept per build."""

from importlib.util import module_from_spec, spec_from_file_location
import inspect
from pathlib import Path
import time
from uuid import uuid4

import pytest

from app.core.config import settings
from app.services.system import load_cost
from app.services.system.models import LoadCosts, LoadReading

# The real one: tests at large never start measuring (``conftest``).
START = load_cost._start


@pytest.fixture
def loads(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Each part's load as ``(core, core + 10 MB per letter of its name)``,
    and the modules asked for, in order."""
    asked: list[str] = []

    async def load(module: str, under: list[str]) -> LoadReading:
        asked.append(module)
        name = module.rsplit(".", 1)[-1]
        if name == "broken":
            raise load_cost.LoadError(f"{module} would not import")
        return LoadReading(before=100, after=100 + len(name) * 10_000_000)

    # A build of its own: the cache keeps a build's measurement.
    monkeypatch.setattr(settings, "BUILD_ID", f"test-{uuid4().hex}")
    monkeypatch.setattr(load_cost, "_load", load)
    monkeypatch.setattr(load_cost, "_start", START)
    monkeypatch.setattr(
        load_cost,
        "parts",
        lambda: {
            "service_ai": "app.services.ai",
            "web_frontend": "app.components.web_frontend",
            "service_broken": "app.services.broken",
        },
    )
    return asked


async def test_each_part_is_measured_alone_on_top_of_the_core(
    loads: list[str],
) -> None:
    await load_cost.measure()
    assert await load_cost.costs() == LoadCosts(
        core=100, parts={"service_ai": 20_000_000, "web_frontend": 120_000_000}
    )
    assert loads == [
        "app.services.ai",
        "app.components.web_frontend",
        "app.services.broken",
    ]


async def test_until_it_is_measured_it_says_so_and_measures_once(
    loads: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no worker, the first look starts it in this process; looks
    while it runs wait on the same one."""
    monkeypatch.setattr(load_cost, "QUEUED", False)
    assert await load_cost.costs() is None
    assert await load_cost.costs() is None
    assert load_cost._task is not None
    await load_cost._task
    assert loads.count("app.services.ai") == 1
    assert (await load_cost.costs()).parts["service_ai"] == 20_000_000


async def test_with_a_worker_the_worker_measures_once(
    loads: list[str], queued: list[tuple[object, ...]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each load briefly costs what it measures, which a webserver at its
    memory limit has no room for: the first look hands it to the worker,
    and looks until it is done do not hand it again."""
    from app.core.constants import QueueName

    monkeypatch.setattr(load_cost, "QUEUED", True)
    for _ in range(2):
        assert await load_cost.costs() is None
        assert load_cost._task is not None
        await load_cost._task
    assert queued == [("measure_load_cost_task", QueueName.SYSTEM)]
    assert loads == []


async def test_one_process_of_many_measures(
    loads: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The claim: another process, or this one again after a failed run,
    leaves it to the holder."""
    monkeypatch.setattr(load_cost, "QUEUED", False)
    await load_cost._hand_off()
    await load_cost._hand_off()
    assert loads.count("app.services.ai") == 1


async def test_a_build_already_measured_is_not_measured_again(
    loads: list[str],
) -> None:
    """A pass queued behind another (the worker down a while, an hourly
    claim each time) finds the build measured and leaves it."""
    await load_cost.measure()
    await load_cost.measure()
    assert loads.count("app.services.ai") == 1


async def test_measuring_on_its_own_closes_what_it_opened(
    loads: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Run as the worker runs it (``-m``), it closes the cache's pool while
    its loop still runs, rather than logging "Event loop is closed"."""
    from app.core import boot

    closed: list[bool] = []

    async def release() -> None:
        closed.append(True)

    monkeypatch.setattr(boot, "release", release)
    await load_cost.measure_and_release()
    assert closed == [True]
    assert loads


@pytest.mark.parametrize(("hours", "kept"), [(23, True), (25, False)])
async def test_a_measurement_is_kept_a_day(
    loads: list[str], monkeypatch: pytest.MonkeyPatch, hours: int, kept: bool
) -> None:
    monkeypatch.setattr(load_cost, "_start", lambda: None)
    reading = LoadCosts(core=100, parts={})
    taken = time.monotonic() - hours * 3600
    monkeypatch.setattr(load_cost, "_held", (load_cost._key(), taken, reading))
    assert await load_cost.costs() == (reading if kept else None)


async def test_a_change_to_how_it_measures_measures_again(
    loads: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Kept per build and per way of measuring: a development build is
    always ``dev``, so a new way would otherwise show the old one's."""
    await load_cost.measure()
    assert await load_cost.costs() is not None
    monkeypatch.setattr(load_cost, "_METHOD", "changed")
    assert await load_cost.costs() is None


async def test_a_module_is_loaded_in_a_fresh_python() -> None:
    """Its memory in use before and after, from a Python of its own."""
    read = await load_cost._load("decimal", ["json"])
    assert 0 < read.before <= read.after


@pytest.mark.parametrize(
    ("script", "why"),
    [
        ("raise SystemExit('out of memory')", "out of memory"),  # as it said it
        ("", "no reading"),
        ("print('loading...')", "no reading"),
    ],
)
async def test_a_load_that_gives_no_reading_says_why(
    monkeypatch: pytest.MonkeyPatch, script: str, why: str
) -> None:
    """``measure`` leaves that part out and goes on to the next."""
    monkeypatch.setattr(load_cost, "_SCRIPT", script)

    with pytest.raises(load_cost.LoadError, match=why):
        await load_cost._load("decimal", [])


def test_every_service_and_the_webservers_components_are_measured() -> None:
    """Keyed as the name registry keys them; the worker's and the
    scheduler's entry points are their own processes'."""
    found = load_cost.parts()
    assert found["service_system"] == "app.services.system"
    assert found["backend"] == "app.components.backend"
    assert not load_cost.OWN_PROCESS & set(found)


def test_only_a_component_can_be_its_own_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The scheduler service shares the scheduler component's name, and
    runs in the webserver: it is measured."""

    class Both:
        """A tree with a scheduler and a worker in each group."""

        def packages_in(self, package: str) -> list[str]:
            return ["scheduler", "worker"]

    monkeypatch.setattr(load_cost.source_index, "project", Both)
    assert load_cost.parts() == {
        "service_scheduler": "app.services.scheduler",
        "service_worker": "app.services.worker",
    }


def test_a_part_is_measured_on_top_of_the_parts_it_uses() -> None:
    """The web frontend's Overseer pages import every service: loaded
    alone it would count them all again. On top of what it uses, it is its
    own code and libraries. A part that imports it back (the server's
    routes import every service, and AI imports the server) is not used:
    loading it first would load this part too."""
    imported = {
        "app.services.ai": {"app.components.backend.api.deps", "pydantic_ai"},
        "app.components.backend": {"app.services.ai.router"},
        "app.components.web_frontend": {"app.services.ai.service", "jinja2"},
    }
    assert load_cost.uses("app.components.web_frontend", imported) == [
        "app.services.ai"
    ]
    assert load_cost.uses("app.services.ai", imported) == []


@pytest.mark.parametrize("part", ["the script", "what counts as used"])
def test_a_change_to_either_half_of_the_measuring_is_a_new_way(
    tmp_path: Path, part: str
) -> None:
    """A development build is always ``dev``: a way not told from the old
    one shows its figures for a day."""
    source = inspect.getsource(load_cost)
    if part == "the script":
        changed = source.replace('_SCRIPT = f"""\n', '_SCRIPT = f"""\n# new\n')
    else:
        rule = inspect.getsource(load_cost.uses)
        changed = source.replace(rule, rule + "    return []\n")
    assert changed != source
    (tmp_path / "changed.py").write_text(changed)
    name = f"{load_cost.__package__}.changed"  # beside it, for its imports
    spec = spec_from_file_location(name, tmp_path / "changed.py")
    assert spec and spec.loader
    module = module_from_spec(spec)
    spec.loader.exec_module(module)

    assert module._METHOD != load_cost._METHOD
