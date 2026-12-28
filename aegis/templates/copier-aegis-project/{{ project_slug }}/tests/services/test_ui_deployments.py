"""What is deployed, as Overseer shows it in htmx and Flet alike
(``ui_deployments``): the live build and when it went live, the host it runs
on, and the database backups beside it."""

from datetime import UTC, datetime, timedelta
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from app.core.config import settings
from app.services.system import backup, deploy_fit, health, ui_deployments
from tests._fake_runtime import SERVER, FakeRuntime, use_runtime

has_backups = pytest.mark.skipif(
    not hasattr(backup, "list_backups"), reason="no scheduled database backups"
)


@pytest.fixture(autouse=True)
def healthy(monkeypatch: pytest.MonkeyPatch) -> None:
    healthy = SimpleNamespace(overall_healthy=True)
    monkeypatch.setattr(health, "last_system_status", lambda: healthy)


async def test_the_live_build_its_commit_and_when_it_went_live(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "BUILD_ID", "abc1234")
    use_runtime(monkeypatch, FakeRuntime(SERVER))
    now = dict(await ui_deployments.now())
    assert (now["Build"], now["Commit"]) == ("abc1234", "abc1234")
    assert now["Live since"].endswith("(5 hours ago)")
    assert now["Health"] == "Healthy"


async def test_a_build_with_uncommitted_changes_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "BUILD_ID", "abc1234-dirty-1759500000")
    use_runtime(monkeypatch, FakeRuntime(SERVER))
    now = dict(await ui_deployments.now())
    assert now["Commit"] == "abc1234, with uncommitted changes"


async def test_a_local_build_has_no_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "BUILD_ID", "dev")
    use_runtime(monkeypatch, FakeRuntime(SERVER))
    now = dict(await ui_deployments.now())
    assert now["Build"] == "dev, this machine" and "Commit" not in now


async def test_the_host_it_runs_on(monkeypatch: pytest.MonkeyPatch) -> None:
    use_runtime(monkeypatch, FakeRuntime(SERVER))
    host = await ui_deployments.host()
    assert host["note"] is None
    facts = dict(host["facts"])
    assert facts["CPUs"] == "4"
    assert facts["Memory"] == "8.0 GB"
    assert facts["Disk"] == "60.0 GB of 100.0 GB used (60.0%)"
    assert facts["Docker"] == "27.1.1"


async def test_a_runtime_that_does_not_answer_says_why(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_runtime(monkeypatch, FakeRuntime(SERVER, fail=True))
    host = await ui_deployments.host()
    assert host["facts"] == [] and "not answering" in host["note"]


def _backup(directory: Path, stamp: str, size: int, age: timedelta) -> None:
    path = directory / f"{backup.BACKUP_FILE_PREFIX}{stamp}{backup.BACKUP_FILE_SUFFIX}"
    path.write_bytes(b"x" * size)
    when = (datetime.now() - age).timestamp()
    os.utime(path, (when, when))


@has_backups
def test_the_backups_newest_first_with_size_and_age(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(settings, "DATABASE_BACKUP_DIR", str(tmp_path))
    _backup(tmp_path, "20261001_020000", 2048, timedelta(days=2))
    _backup(tmp_path, "20261003_020000", 4096, timedelta(hours=3))
    view = ui_deployments.backups()
    assert view["note"] is None
    assert [(r["size"], r["taken"]) for r in view["rows"]] == [
        ("4.0 KB", "3 hours ago"),
        ("2.0 KB", view["rows"][1]["taken"]),
    ]
    assert view["rows"][0]["name"].endswith(
        f"20261003_020000{backup.BACKUP_FILE_SUFFIX}"
    )


@has_backups
def test_no_backups_yet_says_where_they_go(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(settings, "DATABASE_BACKUP_DIR", str(tmp_path / "none"))
    view = ui_deployments.backups()
    assert view["rows"] == [] and str(tmp_path / "none") in view["note"]


RECORD: dict[str, Any] = {
    "build_id": "abc1234",
    "started_at": datetime.now(UTC) - timedelta(hours=3),
    **dict.fromkeys(("deployed_by", "deployed_from", "health", "backup")),
    "rolled_back_to": None,
}


@pytest.mark.parametrize(
    ("said", "shown"),
    [
        ({}, ["", "", "", "", ""]),
        (
            {"deployed_by": "ada", "deployed_from": "laptop", "health": "healthy"}
            | {"backup": "notes.db", "rolled_back_to": "def5678"},
            ["ada", "laptop", "healthy", "notes.db", "Back to def5678"],
        ),
    ],
)
def test_a_deploy_is_a_row_of_what_its_record_says(
    said: dict[str, str], shown: list[str]
) -> None:
    told = ui_deployments.history_rows([RECORD | said])
    [row] = told["rows"]

    assert told["note"] is None and told["events_note"]
    assert (row["build"], row["started"]) == ("abc1234", "3 hours ago")
    assert [row[k] for k in ("by", "from", "health", "backup", "rollback")] == shown


@pytest.mark.parametrize(
    ("said", "by"),
    [
        (None, None),  # no record of this build
        ({}, None),
        ({"deployed_by": "ada"}, "ada"),
        ({"deployed_by": "ada", "deployed_from": "laptop"}, "ada from laptop"),
    ],
)
async def test_the_live_build_says_who_deployed_it(
    monkeypatch: pytest.MonkeyPatch, said: dict[str, str] | None, by: str | None
) -> None:
    pytest.importorskip("sqlalchemy")
    record = None if said is None else SimpleNamespace(**RECORD | said)
    history = SimpleNamespace(get=AsyncMock(return_value=record))
    monkeypatch.setitem(sys.modules, "app.components.deploy.history", history)
    use_runtime(monkeypatch, FakeRuntime(SERVER))

    assert dict(await ui_deployments.now()).get("Deployed by") == by


@pytest.mark.parametrize(
    ("used", "limit", "cpus", "images", "tones", "verdict"),
    [
        # The server has 1648 MiB, 2 CPUs and 20 GiB left for the stack.
        (500, 1648, (2,), 16, ["ok", "ok", "ok"], "ok"),
        (500, 1649, (2,), 10, ["warn", "ok", "ok"], "warn"),
        (1649, 1649, (2,), 10, ["error", "ok", "ok"], "error"),
        (500, None, (1.5, 1.5), 10, ["ok", "muted", "ok"], "ok"),  # they share
        (500, None, (3,), 10, ["ok", "error", "ok"], "error"),  # it cannot start
        (500, None, (None,), 17, ["ok", "ok", "warn"], "warn"),
        (500, None, (None,), 21, ["ok", "ok", "error"], "error"),
    ],
)
def test_a_server_is_too_small_where_the_stack_does_not_fit(
    used: int,
    limit: int | None,
    cpus: tuple[float | None, ...],
    images: int,
    tones: list[str],
    verdict: str,
) -> None:
    mib, gib = deploy_fit.MIB, deploy_fit.GIB
    each = {"used": used * mib // len(cpus), "memory": limit and limit * mib}
    services = [{"name": f"s{i}", "cpus": n} | each for i, n in enumerate(cpus)]
    found = {"services": services, "images": images * gib, "data": 0}

    told = deploy_fit.fit(found, {"memory_mb": 2048, "vcpus": 2, "disk_gb": 25})

    assert [row["tone"] for row in told["rows"]] == tones
    assert told["headline"] == deploy_fit.VERDICTS[verdict]
    disk = told["rows"][-1]
    assert disk["solid"] == round(100 * images / max(images, 20), 1)


def test_each_services_limit_is_a_piece_of_the_bar_the_largest_first() -> None:
    """One with no limit can take what it uses, at the least; one this
    machine does not run is named, its use unknown."""
    services = [
        {"name": "web", "used": 412 * deploy_fit.MIB, "memory": None, "cpus": None},
        {"name": "db", "used": None, "memory": 824 * deploy_fit.MIB, "cpus": None},
    ]
    found = {"services": services, "images": 4 * deploy_fit.GIB, "data": deploy_fit.GIB}

    told = deploy_fit.fit(found, {"memory_mb": 2048, "vcpus": 2, "disk_gb": 25})

    memory, _, disk = told["rows"]
    pieces = [(s["name"], s["x"], s["width"]) for s in memory["segments"]]
    assert pieces == [("db", 0.0, 50.0), ("web", 50.0, 25.0)]
    assert (memory["solid"], disk["solid"]) == (25.0, 25.0)
    assert memory["figures"].endswith("not running here: db")
