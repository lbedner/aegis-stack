"""The CPU load-test workload runs off the worker's event loop.

Every worker backend runs async tasks on one event loop per process, and
the loop also runs the claim keep-alive, heartbeats and runtime reports, so
the CPU work goes through ``cpu_bound`` (its behaviour is tested in
``tests/test_concurrency.py``).
"""

import asyncio
from contextlib import nullcontext
from typing import Any

import pytest

from app.services import load_test_workloads


def test_the_cpu_workload_runs_through_cpu_bound(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Any] = []

    async def cpu_bound(fn: Any, *args: Any) -> dict[str, str]:
        seen.append(fn)
        return {"status": "completed"}

    monkeypatch.setattr(load_test_workloads, "cpu_bound", cpu_bound)

    assert asyncio.run(load_test_workloads.run_cpu_intensive())["status"] == "completed"
    assert seen == [load_test_workloads._cpu_work]


def test_the_cpu_workload_says_what_it_did(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every size it draws is ten, so what it did is known."""
    monkeypatch.setattr(load_test_workloads.random, "randint", lambda low, high: 10)

    did = load_test_workloads._cpu_work("t1")

    primes = [11, 13, 17, 19, 23, 29, 31, 37, 41, 43]
    primes += [47, 53, 59, 61, 67, 71, 73, 79, 83, 89]
    assert (did["task_id"], did["fibonacci_result"]) == ("t1", "89")
    assert did["primes_found"] == primes
    assert did["math_result"] == 30.43  # a tenth of each i squared and its root
    assert did["encoding_operations"] == 10 * 10**3  # ten products of 10 x 10
    counted = [did[k] for k in ("sorted_data_size", "hash_operations")]
    assert counted == [10, 10] and len(did["hash_sample"]) == 3


@pytest.mark.parametrize(
    ("drawn", "succeeded", "failed", "hits"),
    [(0, 7, 0, 3), (-1, 5, 2, 0)],  # every call and read found, or none
)
async def test_the_io_workload_counts_each_kind_it_waited_for(
    monkeypatch: pytest.MonkeyPatch, drawn: int, succeeded: int, failed: int, hits: int
) -> None:
    monkeypatch.setattr(load_test_workloads.random, "randint", lambda low, high: 10)
    monkeypatch.setattr(load_test_workloads.random, "choice", lambda of: of[drawn])

    did = await load_test_workloads.run_io_simulation("t1")

    assert did["processing_results"] == {
        "total_rows_processed": 20,
        "success_operations": succeeded,
        "error_operations": failed,
        "cache_hits": hits,
    }
    assert did["total_concurrent_operations"] == 7
    assert did["total_simulated_delay_ms"] == 5.5


async def test_the_memory_workload_adds_up_what_it_held(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(load_test_workloads.random, "randint", lambda low, high: 200)

    did = await load_test_workloads.run_memory_operations("t1")

    sums = ("list_sum", "nested_sum", "temp_sum", "max_value", "min_value")
    assert [did[k] for k in sums] == [19900, 50 * 380, 100 * 45, 199, 0]
    assert (did["dict_keys_count"], did["list_squares_sample"]) == (50, 100)


@pytest.mark.parametrize(("roll", "fails"), [(0.19, True), (0.2, False)])
async def test_the_failing_workload_fails_one_time_in_five(
    monkeypatch: pytest.MonkeyPatch, roll: float, fails: bool
) -> None:
    monkeypatch.setattr(load_test_workloads.random, "random", lambda: roll)

    with pytest.raises(Exception, match="task t1") if fails else nullcontext():
        did = await load_test_workloads.run_failure_testing("t1")
        assert did["status"] == "completed"
