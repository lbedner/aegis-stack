"""A plugin's worker queue gets a worker, with what the plugin says it needs.

Compose runs one worker container per queue, so a queue a plugin ships
(``app/components/worker/queues/<name>.py``) would have no process reading it
unless the plugin says so. ``PluginSpec.worker_queues`` names them, bare or as
a ``WorkerQueueWiring`` with a concurrency and a memory limit.
"""

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from aegis.constants import WorkerBackends
from aegis.core.plugins.composer import PLUGINS_ANSWER_KEY, serialize_plugin_to_answer
from aegis.core.plugins.spec import WorkerQueueWiring
from tests._files import write_tree
from tests._plugins import plugin
from tests.core._compose import compose, render
from tests.core._templates import APP


def _media(*queues: str | WorkerQueueWiring) -> dict[str, Any]:
    """The answers of a project with a ``media`` plugin that has ``queues``."""
    spec = plugin("media", worker_queues=list(queues))
    return {PLUGINS_ANSWER_KEY: [serialize_plugin_to_answer(spec)]}


def _services(overlay: str = "", **answers: Any) -> dict[str, Any]:
    answers = {"include_worker": True, "include_redis": True, **answers}
    return compose(overlay, **answers)["services"]


def test_the_answer_carries_the_queues() -> None:
    bare, wired = "crawler", WorkerQueueWiring("media", concurrency=2, memory="1G")
    (answer,) = _media(bare, wired)[PLUGINS_ANSWER_KEY]
    assert answer["worker_queues"] == ["crawler", "media"]
    assert answer["worker_queue_settings"] == [
        {"name": "media", "concurrency": 2, "max_wait_seconds": None, "memory": "1G"}
    ]


@pytest.mark.parametrize("backend", WorkerBackends.ALL)
def test_a_worker_stack_runs_the_plugins_queue(backend: str) -> None:
    worker = _services(worker_backend=backend, **_media("media"))["worker-media"]
    assert worker["command"] == ["worker", "media"]
    assert "WORKER_QUEUE_TYPE=media" in worker["environment"]
    # One process, so that a host paced per process stays paced. arq runs no
    # other number and names none.
    processes = [e for e in worker["environment"] if e.startswith("WORKER_PROCESSES=")]
    one = "WORKER_PROCESSES=${MEDIA_WORKER_PROCESSES:-1}"
    assert processes == [one] * (backend != WorkerBackends.ARQ)


def test_dev_mounts_the_plugins_worker_and_no_worker_component_has_none() -> None:
    overlay = _services("dev", **_media("media"))
    assert overlay["worker-media"] == {"volumes": [".:/code"]}
    assert "worker-media" not in _services(include_worker=False, **_media("media"))


@pytest.mark.parametrize(
    ("queue", "memory"),
    [("media", "512M"), (WorkerQueueWiring("media", memory="1G"), "1G")],
)
def test_the_worker_gets_the_memory_its_work_needs(
    queue: str | WorkerQueueWiring, memory: str
) -> None:
    """A 1080p ffmpeg encode peaked at 520 MB and was killed on its first
    real job. The environment still wins."""
    limits = _services(**_media(queue))["worker-media"]["deploy"]["resources"]["limits"]
    assert limits["memory"] == f"${{MEDIA_WORKER_MEMORY:-{memory}}}"


def test_memory_is_dockers_spelling() -> None:
    """Rendered into compose as is, so it is refused at the spec."""
    with pytest.raises(ValueError, match="memory"):
        _media(WorkerQueueWiring(name="media", memory="lots"))


@pytest.mark.parametrize(
    ("queues", "added"),
    [
        (["media"], {}),
        # A queue that set only its memory keeps the project's number of jobs.
        ([WorkerQueueWiring("media", memory="1G")], {}),
        ([WorkerQueueWiring("media", concurrency=2)], {"media": (2, 300)}),
        (
            [WorkerQueueWiring("media", concurrency=2, max_wait_seconds=900)],
            {"media": (2, 900)},
        ),
    ],
)
def test_the_app_runs_the_queue_at_the_plugins_concurrency(
    tmp_path: Path,
    queues: list[str | WorkerQueueWiring],
    added: dict[str, tuple[int, int]],
) -> None:
    """A media conversion is an ffmpeg child holding a core: ten at once on a
    2-vCPU box makes the app unresponsive (#1870)."""
    core = "app/core"
    defaults = f"{core}/plugin_queue_defaults.py"
    plain = ("constants.py", "queue_workers.py")
    files = {f"{core}/{name}": (APP / "core" / name).read_text() for name in plain}
    files[defaults] = render(
        f"{defaults}.jinja", include_worker=True, **_media(*queues)
    )
    write_tree(tmp_path, files)
    show = (
        "import json; from app.core.queue_workers import DEFAULT_QUEUES as each;"
        "print(json.dumps({k: [q.concurrency, q.max_wait_seconds]"
        " for k, q in each.items()}))"
    )
    shown = subprocess.run(
        [sys.executable, "-c", show], cwd=tmp_path, capture_output=True, check=True
    )
    settings = {name: tuple(each) for name, each in json.loads(shown.stdout).items()}
    assert settings == {"load_test": (50, 300), "system": (15, 300)} | added
