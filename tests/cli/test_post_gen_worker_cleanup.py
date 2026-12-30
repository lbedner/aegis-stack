"""The template carries one copy of a worker file per backend. After ``init``
the backend chosen has the plain name, the others are gone, and an update,
which cleans up again, takes nothing away (issue #672)."""

from pathlib import Path

import pytest

from aegis.constants import AnswerKeys, WorkerBackends
from aegis.core.post_gen_tasks import cleanup_components
from tests._files import read_tree, write_tree

QUEUES = "app/components/worker/queues"
# Under each plain name the template ships arq's.
EVERY_BACKEND = (
    f"{QUEUES}/system",
    f"{QUEUES}/load_test",
    "app/components/worker/pools",
    "app/components/worker/registry",
    "app/components/backend/api/worker",
    "app/services/load_test/worker/service",
    "app/services/system/health_worker",
)
NOT_ARQ = ("app/components/worker/broker", "app/components/worker/middleware")
ARQ_ONLY = (f"{QUEUES}/mine", "app/components/worker/arq_hooks")


@pytest.mark.parametrize("backend", WorkerBackends.ALL)
def test_the_backends_own_files_are_what_is_left(tmp_path: Path, backend: str) -> None:
    others = [name for name in WorkerBackends.ALL if name != WorkerBackends.ARQ]
    write_tree(
        tmp_path,
        {
            f"{QUEUES}/__init__.py": "",
            **{f"{stem}.py": "arq" for stem in EVERY_BACKEND + ARQ_ONLY},
            **{
                f"{stem}_{other}.py": other
                for stem in EVERY_BACKEND + NOT_ARQ
                for other in others
            },
        },
    )
    context = {AnswerKeys.WORKER: True, AnswerKeys.WORKER_BACKEND: backend}
    own = ARQ_ONLY if backend == WorkerBackends.ARQ else NOT_ARQ
    left = {f"{stem}.py": backend for stem in EVERY_BACKEND + own}

    for _ in ("init", "update"):
        cleanup_components(tmp_path, context)

        assert read_tree(tmp_path) == {f"{QUEUES}/__init__.py": "", **left}
