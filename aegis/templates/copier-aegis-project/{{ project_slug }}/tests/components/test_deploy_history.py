"""Deploy history: one row per build that went live.

Two writers fill the same row, keyed by the build id. The app records a new
build when it starts, which covers every way code reaches the server; the
deployer adds what only it knows (who, from where, health, the backup, a
rollback) through ``deploy record``.

``deploy_event`` keeps everything else done to the server: each backup,
rollback, upload, off-site copy and restore drill, who did it, from where, and
how it went. ``aegis`` writes them through ``deploy event`` (over SSH, as it
writes ``deploy record``); jobs in the app call ``record_event`` directly.
Tests run on the app-owned database the suite redirects ``get_async_session``
to.
"""

import asyncio
from datetime import datetime
import json
from typing import Any

import pytest
from sqlmodel import select

from app.components.backend.startup import deploy_history as startup
from app.components.deploy import history
from app.components.deploy.models import Deployment
from app.core.config import Settings, settings
from app.core.db import get_async_session
from app.core.discovery import present
from tests._cli import printed
from tests._deploy_events import no_deploy_events, no_deploys  # noqa: F401

# Each test writes a row and reads it back; the repeats are the scenario.
pytestmark = [
    pytest.mark.queryspy(allow_n_plus_one=True),
    pytest.mark.usefixtures("no_deploys", "no_deploy_events"),
]

BUILD = "a1b2c3d"
ADA = "Ada <ada@example.org>"


def _read(*args: str) -> list[dict[str, Any]]:
    """The rows it printed, as the protocol reads them over SSH: its last
    line, whatever the app logged before it."""
    return json.loads(printed("deploy", *args).strip().splitlines()[-1])


async def _rows() -> list[Deployment]:
    async with get_async_session() as db:
        return list((await db.exec(select(Deployment))).all())


async def test_a_new_build_is_recorded_once_when_it_starts() -> None:
    await history.record_start(BUILD)
    await history.record_start(BUILD)

    rows = await _rows()
    assert [(row.build_id, row.finished_at) for row in rows] == [(BUILD, None)]


async def test_a_dev_build_is_not_recorded() -> None:
    await history.record_start(Settings.model_fields["BUILD_ID"].default)

    assert await _rows() == []


def test_the_deployer_fills_in_what_only_it_knows() -> None:
    """``aegis deploy`` runs ``deploy record``, and the protocol reads
    ``deploy history`` back."""
    asyncio.run(history.record_start(BUILD))
    (started,) = [row.started_at for row in asyncio.run(_rows())]

    printed(
        "deploy",
        "record",
        *("--build", BUILD, "--by", ADA, "--from", "ada-laptop"),
        *("--health", "passed", "--backup", "20261003_220000", "--rolled-back"),
    )

    (row,) = _read("history")
    assert row.pop("finished_at") is not None
    assert datetime.fromisoformat(row.pop("started_at")) == started
    assert row == {
        "build_id": BUILD,
        "deployed_by": ADA,
        "deployed_from": "ada-laptop",
        "health": "passed",
        "backup": "20261003_220000",
        "rolled_back_to": settings.BUILD_ID,
    }


async def test_a_deploy_the_app_never_saw_start_still_gets_a_row() -> None:
    """The new build failed its health check before its startup wrote."""
    await history.record_deploy(BUILD, health="failed")

    (row,) = await _rows()
    assert (row.build_id, row.health) == (BUILD, "failed")


async def test_a_rollback_names_the_build_now_running(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """After a rollback the restored build is the one serving, so the app
    names it itself."""
    monkeypatch.setitem(settings.__dict__, "BUILD_ID", "9f8e7d6")

    await history.record_deploy(BUILD, health="failed", rolled_back=True)

    (row,) = await _rows()
    assert row.rolled_back_to == "9f8e7d6"


async def test_the_webserver_records_its_own_build_as_it_starts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(settings.__dict__, "BUILD_ID", BUILD)

    await startup.startup_hook()

    assert [row.build_id for row in await _rows()] == [BUILD]


def test_the_history_reads_newest_first() -> None:
    for build in ("aaa1111", "bbb2222", "ccc3333"):
        asyncio.run(history.record_start(build))
    assert [row["build_id"] for row in _read("history", "--limit", "2")] == [
        "ccc3333",
        "bbb2222",
    ]


async def test_overseer_shows_each_deploy_and_who_made_the_live_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Overseer > Deployments (``ui_deployments``): the history, newest first,
    and on Now who deployed the build that is running."""
    from app.services.system import ui_deployments

    await history.record_start("aaa1111")
    await history.record_deploy(
        "aaa1111",
        deployed_by=ADA,
        deployed_from="ada-laptop",
        health="passed",
        backup="20261003_020000",
    )
    # bbb2222 failed its health check and was rolled back: aaa1111 runs again.
    monkeypatch.setattr(settings, "BUILD_ID", "aaa1111")
    await history.record_deploy(
        "bbb2222", deployed_by="Ada", health="failed", rolled_back=True
    )

    view = await ui_deployments.history()
    assert view["note"] is None
    first, second = view["rows"]
    assert (first["build"], first["health"], first["rollback"]) == (
        "bbb2222",
        "failed",
        "Back to aaa1111",
    )
    assert (second["by"], second["from"], second["backup"]) == (
        ADA,
        "ada-laptop",
        "20261003_020000",
    )
    now = dict(await ui_deployments.now())
    assert now["Deployed by"] == f"{ADA} from ada-laptop"


async def test_a_history_it_cannot_read_says_why(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A build that adds the table runs before it is migrated: Overseer says
    so instead of failing the page."""
    from sqlalchemy.exc import OperationalError

    from app.services.system import ui_deployments

    async def missing(*args: Any, **kwargs: Any) -> Any:
        raise OperationalError("SELECT", {}, Exception("no such table: deployment"))

    monkeypatch.setattr(history, "recent", missing)
    monkeypatch.setattr(history, "get", missing)
    view = await ui_deployments.history()
    assert view["rows"] == [] and "no such table" in view["note"]
    assert "Deployed by" not in dict(await ui_deployments.now())


def test_aegis_records_an_event_and_reads_them_back_newest_first() -> None:
    """What ``aegis`` sends, as one JSON argument (it quotes each); what it
    leaves out is empty."""
    sent = {
        "kind": "upload-storage",
        "outcome": "ok",
        "summary": "Brought 317 files",
        "actor": ADA,
        "origin": "ada-laptop",
        "started_at": "2026-10-16T21:40:00+00:00",
        "detail": {"files": 317},
    }
    printed("deploy", "event", json.dumps(sent))
    printed(
        "deploy", "event", json.dumps({"kind": "restore-drill", "outcome": "failed"})
    )

    newest, older = _read("events")

    assert (newest["kind"], newest["outcome"]) == ("restore-drill", "failed")
    assert (newest["summary"], newest["detail"]) == ("", {})
    assert newest["started_at"] == newest["finished_at"]
    started = datetime.fromisoformat(older.pop("started_at"))
    assert started.replace(tzinfo=None) == datetime(2026, 10, 16, 21, 40)
    del sent["started_at"]
    assert {key: older[key] for key in sent} == sent
    assert older["finished_at"] is not None
    assert [e["kind"] for e in _read("events", "--limit", "1")] == ["restore-drill"]


def test_the_restore_drills_check_is_offered_where_it_can_run() -> None:
    """It checks the nightly off-site copy, which takes a scheduler too."""
    offered = "drill-check" in printed("deploy", "--help")
    assert offered is present("app.components.deploy.drill")


async def test_the_latest_of_a_kind() -> None:
    await history.record_event("offsite", "ok", summary="first")
    await history.record_event("backup", "ok", summary="other")
    await history.record_event("offsite", "failed", summary="second")
    latest = await history.latest_event("offsite")
    assert latest is not None and latest.summary == "second"
    assert await history.latest_event("restore-drill") is None
