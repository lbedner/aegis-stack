"""The engine benchmark aims at the route you asked for, and reads the report.

Both failure modes here are quiet ones: a parser that stops matching
reports zeros, and a half-substituted path benchmarks a 404. Either reads
like a real result.
"""

from __future__ import annotations

from pathlib import Path

import pytest

# Patch where the name is READ, not where it used to live: ``choose_driver``
# resolves ``AB`` and ``shutil`` in ``bench_drivers``, so patching ``bench``
# would set an attribute nothing looks at and the test would pass blind.
from app.cli import bench, bench_drivers
from app.cli.bench_drivers import choose_driver, parse_ab

AB_REPORT = """Concurrency Level:      50
Time taken for tests:   0.361 seconds
Complete requests:      3000
Failed requests:        0
Total transferred:      744000 bytes
Requests per second:    8312.37 [#/sec] (mean)
Time per request:       6.015 [ms] (mean)
Transfer rate:          2013.15 [Kbytes/sec] received

Percentage of the requests served within a certain time (ms)
  50%      6
  66%      7
  95%      7
  99%      8
 100%     14 (longest request)
"""


def test_the_headline_numbers_come_back() -> None:
    sample = parse_ab(AB_REPORT)

    assert sample.throughput == pytest.approx(8312.37)
    assert sample.p50_ms == pytest.approx(6.0)
    assert sample.p95_ms == pytest.approx(7.0)
    assert sample.p99_ms == pytest.approx(8.0)
    assert sample.failed == 0


def test_failures_are_not_silently_zero() -> None:
    sample = parse_ab(
        AB_REPORT.replace("Failed requests:        0", "Failed requests:        17")
    )

    assert sample.failed == 17


def test_unparseable_output_raises_rather_than_reporting_zero() -> None:
    with pytest.raises(ValueError, match="no throughput line"):
        parse_ab("ab: command not understood\n")


async def test_the_route_asked_for_is_the_one_benchmarked() -> None:
    """Left unfilled, a run reports fast uniform 404s that look fine."""

    async def target(path: str, *path_params: str) -> str:
        made = await bench._resolve_target(
            method="get",
            path=path,
            path_param=list(path_params),
            header=[],
            payload=None,
            payload_file=None,
            as_admin=False,
            as_user=False,
            anon=True,
        )
        return made.path

    assert await target("/jobs/{job_id}/events", "job_id=a?b") == "/jobs/a%3Fb/events"
    with pytest.raises(ValueError, match="job_id"):
        await target("/jobs/{job_id}")


@pytest.mark.parametrize(
    ("asked", "ab", "docker", "driver", "why"),
    [
        (("auto", "GET"), True, True, "ab", None),
        (("auto", "POST"), True, True, "ab", None),
        # ab cannot issue it: the slow client, and it says so.
        (("auto", "DELETE"), True, True, "api-load-test", "DELETE"),
        (("api-load-test", "GET"), True, True, "api-load-test", None),
        (("ab-docker", "GET"), True, True, "ab-docker", None),
        # Most Linux has no ab, which is CI and most containers. Docker is
        # already required for a generated project, so the fallback that
        # can still saturate beats the one that cannot.
        (("auto", "GET"), False, True, "ab-docker", ""),
        (("auto", "GET"), False, False, "api-load-test", ""),
    ],
)
def test_the_fastest_driver_the_host_has_is_picked(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    asked: tuple[str, str],
    ab: bool,
    docker: bool,
    driver: str,
    why: str | None,
) -> None:
    binary = tmp_path / "ab"
    if ab:
        binary.touch()
    monkeypatch.setattr(bench_drivers, "AB", str(binary))
    monkeypatch.setattr(
        bench_drivers.shutil,
        "which",
        lambda name: "/usr/bin/docker" if docker else None,
    )
    picked, reason = choose_driver(*asked)
    assert picked == driver
    assert reason is None if why is None else reason and why in reason
