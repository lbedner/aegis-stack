"""Deploy jobs: how far one has come, streamed as it goes, one that stopped and
its way on, and the Jobs page."""

import asyncio
from typing import Any

from fastapi.testclient import TestClient
import pytest

from app.components.deploy.protocol import PROVISION_STEPS
from app.components.web_frontend import overseer_deploy_actions as actions
from tests._fake_redis import FakeRedis
from tests.web import deploy_page
from tests.web.deploy_page import (
    JOBS,
    NEW,
    PAGE,
    READY,
    deploy_card,
    deployed,
    queued,
    ran_job,
)
from tests.web.dom import (
    location,
    none,
    one,
    select,
    text,
    triggers,
)
from tests.web.overseer import (
    frame_html,
    page_html,
    sent_events,
)

store = deploy_page.store
redis = deploy_page.redis
client = deploy_page.client
server = deploy_page.server


def test_a_job_for_an_action_gone_from_the_page_is_not_shown(
    redis: FakeRedis, client: TestClient
) -> None:
    """The quote step went; a quote job still in Redis is not news."""
    ran_job(redis, "quote", {"lines": []}, error="s-1vcpu-2gb is not offered in nyc3")
    none(deploy_card(client), "[data-deploy-job]")


def test_a_provision_that_stopped_offers_resume_and_folds_away_the_rest(
    redis: FakeRedis, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the job on the page: no pickers, no form; delete and the output
    each folded under their own disclosure."""
    deployed(monkeypatch, {"provision": READY | {"status": "provisioning"}})
    lines = {"lines": ["Created server 77", "SSH on 203.0.113.7 did not come up"]}
    ran_job(redis, "provision", lines, error="aegis deploy-provision failed (exit 1)")
    page = page_html(client, NEW)
    none(page, "[data-steps]")
    panel = one(page, '[data-deploy-job="provision"]')
    assert one(panel, '[data-ask="resume"]').get("data-write") is not None
    destroy = one(panel, 'details[data-delete] [data-ask="destroy"]')
    assert one(destroy, "input[name=confirm]").get("pattern") == "my-app"
    output = one(panel, "details[data-output] [data-lines]")
    assert "SSH on 203.0.113.7" in text(output)
    copied = one(panel, "details[data-output] [data-copy]").get("data-copy")
    assert copied == "\n".join(lines["lines"])


def test_one_stopped_so_long_ago_its_job_is_gone_still_offers_resume(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    stopped = {"status": "provisioning", "error": "SSH on 203.0.113.7 timed out."}
    deployed(monkeypatch, {"provision": READY | stopped})
    page = page_html(client, NEW)
    none(page, "[data-steps]")
    panel = one(page, '[data-deploy-job="provision"]')
    assert text(one(panel, "[data-error]")) == stopped["error"]  # why, kept
    one(panel, '[data-ask="resume"]')
    one(panel, 'details[data-delete] [data-ask="destroy"]')


def test_a_failed_delete_of_one_stopped_still_offers_resume(
    redis: FakeRedis, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its server still half made and billed: the way on stays on the page."""
    deployed(monkeypatch, {"provision": READY | {"status": "provisioning"}})
    ran_job(
        redis, "destroy", {"lines": []}, error="aegis deploy-destroy failed (exit 1)"
    )
    panel = one(page_html(client, NEW), '[data-deploy-job="destroy"]')
    one(panel, '[data-ask="resume"]')


def test_resume_asks_the_agent_for_the_provision_on_record(
    redis: FakeRedis, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = f"{actions.PARTIALS}/resume"
    deployed(monkeypatch, {"provision": READY})
    assert triggers(client.post(url))["toast"]["tone"] == "error"
    assert not queued(redis)
    deployed(monkeypatch, {"provision": READY | {"status": "provisioning"}})
    response = client.post(url)
    (request,) = queued(redis)
    assert (request["action"], request["args"]) == ("resume", {})
    assert location(response) == NEW


PLAN = list(PROVISION_STEPS)


def _stages(panel: Any) -> dict[str, str]:
    """The step bar: each step's title and where it stands."""
    return {
        text(li): li.get("data-status")
        for li in select(one(panel, "[data-stages]"), "[data-stage]")
    }


def test_a_server_being_created_shows_its_steps_as_they_go(
    redis: FakeRedis, client: TestClient
) -> None:
    progress = {"steps": PLAN, "at": "boot"}
    job_id = ran_job(
        redis, "provision", {"lines": ["Waiting"], "progress": progress}, running=True
    )
    new = page_html(client, NEW)
    none(new, "[data-steps]")  # only the job, whole, the newest followed
    stream = one(new, f'[sse-connect^="{actions.EVENTS}"]').get("sse-connect")
    assert stream == actions.job_events()
    (frame,) = asyncio.run(sent_events(actions.events(whole=True, max_frames=1)))
    page = page_html(client, actions.job_url(job_id))
    job = '[data-deploy-job="provision"]'
    for panel in (one(new, job), one(frame_html(frame), job), one(page, job)):
        assert _stages(panel) == {
            "Create the server": "done",
            "First boot": "current",
            "Point the name": "todo",
            "Deploy": "todo",
            "Bring my data": "todo",
        }
        none(panel, '[data-ask="resume"]')
    assert one(page, '[data-stage="boot"]').get("aria-current") == "step"


def test_a_failed_provision_marks_the_step_it_stopped_at(
    redis: FakeRedis, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    deployed(monkeypatch, {"provision": READY | {"status": "provisioning"}})
    progress = {"steps": PLAN[:4], "at": "dns"}
    job_id = ran_job(
        redis, "provision", {"lines": [], "progress": progress}, error="exit 1"
    )
    page = page_html(client, actions.job_url(job_id))
    panel = one(page, '[data-deploy-job="provision"]')
    assert list(_stages(panel).values()) == ["done", "done", "failed", "todo"]


def test_a_job_that_marks_no_steps_has_no_step_bar(
    redis: FakeRedis, client: TestClient
) -> None:
    """Other actions, and an agent older than the step bar."""
    ran_job(redis, "provision", {"lines": ["Done"]})
    panel = one(page_html(client, NEW), '[data-deploy-job="provision"]')
    none(panel, "[data-stages]")


def test_a_backup_shows_its_steps_as_they_go(redis: FakeRedis) -> None:
    progress = {"steps": ["database", "files", "documents"], "at": "files"}
    job_id = ran_job(redis, "backup", {"lines": [], "progress": progress}, running=True)
    (frame,) = asyncio.run(sent_events(actions.events(job_id, max_frames=1)))
    panel = one(frame_html(frame), '[data-deploy-job="backup"]')
    assert _stages(panel) == {
        "Database": "done",
        "Code and settings": "current",
        "Documents": "todo",
    }
    # A backup is no server being made: it stays on the Overview.
    assert not actions.creating({"action": "backup", "status": "running"})


def test_steps_a_job_does_not_declare_draw_no_bar(redis: FakeRedis) -> None:
    """An older CLI, whose deploy let its backup mark the bar: a deploy's
    bar never shows a backup's steps."""
    progress = {"steps": ["database", "files", "documents"], "at": "files"}
    ran_job(redis, "deploy", {"lines": [], "progress": progress}, running=True)
    (frame,) = asyncio.run(sent_events(actions.events(max_frames=1)))
    none(one(frame_html(frame), '[data-deploy-job="deploy"]'), "[data-stages]")


def test_a_deploy_shows_its_steps_as_they_go(redis: FakeRedis) -> None:
    progress = {"steps": ["backup", "upload", "build", "health"], "at": "build"}
    job_id = ran_job(redis, "deploy", {"lines": [], "progress": progress}, running=True)
    (frame,) = asyncio.run(sent_events(actions.events(job_id, max_frames=1)))
    panel = one(frame_html(frame), '[data-deploy-job="deploy"]')
    assert _stages(panel) == {
        "Back up": "done",
        "Send the code": "done",
        "Build and start": "current",
        "Check it answers": "todo",
    }


def _opened(panel: Any) -> str:
    """Where a card's job opens: its page under Jobs."""
    return one(panel, "a[data-job-link]").get("href")


@pytest.mark.usefixtures("server")
def test_the_card_shows_where_its_job_stands_and_opens_it_whole(
    redis: FakeRedis, client: TestClient
) -> None:
    """The bar and the line it is on; its output on its own page."""
    job_id = ran_job(redis, "deploy", {"lines": ["Building webserver"]}, running=True)
    panel = one(page_html(client, PAGE), '[data-deploy-job="deploy"]')
    none(panel, "[data-output]")
    assert _opened(panel) == f"{JOBS}?job={job_id}"


@pytest.mark.usefixtures("server")
def test_the_jobs_page_shows_the_picked_job_whole_beside_every_job(
    redis: FakeRedis, client: TestClient
) -> None:
    """Newest first, each opening here; the picked one (the newest unless
    another is asked for) with its output, streamed while it runs."""
    lines = {"lines": ["Snapshotting SQLite database..."]}
    backup = ran_job(redis, "backup", lines, started="2026-10-15T10:00:00+00:00")
    deploy = ran_job(
        redis,
        "deploy",
        {"lines": ["Building webserver"]},
        running=True,
        started="2026-10-15T11:00:00+00:00",
    )
    page = page_html(client, JOBS)
    links = [a.get("href") for a in select(page, "[data-jobs] tbody a")]
    assert links == [f"{JOBS}?job={deploy}", f"{JOBS}?job={backup}"]
    shown = one(page, "[data-deploy-job]")
    assert shown.get("data-deploy-job") == "deploy"
    none(shown, "a[data-job-link]")  # already here
    stream = one(page, f'[sse-connect^="{actions.EVENTS}"]').get("sse-connect")
    assert stream == actions.job_events(deploy)
    (frame,) = asyncio.run(sent_events(actions.events(deploy, max_frames=1)))
    assert "Building webserver" in frame  # streamed whole
    page = page_html(client, f"{JOBS}?job={backup}")
    shown = one(page, '[data-deploy-job="backup"]')
    assert "Snapshotting" in text(one(shown, "details[data-output] [data-lines]"))
    none(page, f'[sse-connect^="{actions.EVENTS}"]')  # done: nothing to follow


@pytest.mark.usefixtures("server")
def test_without_jobs_the_jobs_page_says_so(client: TestClient) -> None:
    page = page_html(client, JOBS)
    none(page, "[data-deploy-job]")
    assert "No deploy jobs" in text(one(page, "[data-jobs]"))


def test_the_newest_job_streams_as_the_cards_show_it(redis: FakeRedis) -> None:
    """While it runs, that it does and a link to it; its steps and output
    on its own page; once it ends, nothing (Jobs keeps it)."""
    progress = {"steps": ["database", "files"], "at": "files"}
    result = {"lines": ["Snapshotting SQLite database..."], "progress": progress}
    job_id = ran_job(redis, "backup", result, running=True)
    (frame,) = asyncio.run(sent_events(actions.events(max_frames=1)))
    assert frame.startswith(f"event: {actions.EVENT}")
    panel = one(frame_html(frame), '[data-deploy-job="backup"]')
    assert _opened(panel) == actions.job_url(job_id)
    none(panel, "[data-stages], [data-output]")
    ran_job(redis, "backup", {"lines": ["Backup complete"]})
    (frame,) = asyncio.run(sent_events(actions.events(max_frames=1)))
    none(frame_html(frame), "[data-deploy-job] p, [data-deploy-job] a")
