"""The system queue's own tasks (``simple_system_tasks``)."""

import asyncio

import pytest

from app.components.worker.tasks import simple_system_tasks


class _Measuring:
    """A child Python still measuring: it never exits on its own."""

    returncode: int | None = None

    def __init__(self) -> None:
        self.killed = False

    async def wait(self) -> int:
        await asyncio.Event().wait()
        return 0

    def kill(self) -> None:
        self.killed = True


async def test_a_measuring_cut_short_takes_its_python_with_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The worker's time limit cancels the task as its claim runs out: a
    child left measuring would run beside the next pass, the double memory
    spike measuring in the worker exists to avoid."""
    child = _Measuring()

    async def spawn(*args: str) -> _Measuring:
        return child

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    task = asyncio.create_task(simple_system_tasks.measure_load_costs())
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert child.killed
