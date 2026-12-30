"""The tracker over HTTP: a repo is added, synced and read back."""

from importlib.util import find_spec
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from tests._audit import as_admin, at_localhost
from tests._crud import AnOperators, Creates, Deletes, with_sign_in
from tests._tracker import REPO, FakeRepo, being_read, issue, milestone, run_by_admins
from tests._webhooks import SECRET, signature

# Each test adds a source, syncs it and reads it back.
pytestmark = pytest.mark.queryspy(allow_n_plus_one=True)
TRACKER = "/api/v1/tracker"


class TestSources(AnOperators, Creates, Deletes):
    path = f"{TRACKER}/sources"
    needs = {"location": REPO}
    refuses = ({"location": "nonsense"}, {"provider": "nowhere"})


@pytest.fixture
def repo(monkeypatch: pytest.MonkeyPatch) -> FakeRepo:
    return FakeRepo(monkeypatch)


def _add(client: TestClient) -> int:
    added = client.post(f"{TRACKER}/sources", json={"location": REPO})
    assert added.status_code == 201, added.text
    return added.json()["id"]


def test_a_repo_is_added_synced_and_read_back(
    authenticated_client: TestClient, repo: FakeRepo
) -> None:
    client = as_admin(authenticated_client)
    repo.milestones = [milestone(7, "Launch")]
    repo.issues = [issue(1, "Login is broken", milestone={"number": 7})]
    source_id = _add(client)

    synced = client.post(f"{TRACKER}/sources/{source_id}/sync")
    assert synced.status_code == 200 and synced.json()["synced_at"]
    (launch,) = client.get(f"{TRACKER}/milestones", params={"state": "open"}).json()
    (login,) = client.get(f"{TRACKER}/items", params={"milestone": "7"}).json()
    assert (launch["title"], login["title"]) == ("Launch", "Login is broken")
    assert client.get(f"{TRACKER}/items", params={"offset": 1}).json() == []
    # Past what a database counts to is past them all.
    assert client.get(f"{TRACKER}/items", params={"offset": 10**20}).json() == []
    for number, titles in ((1, ["Login is broken"]), (2, [])):
        one = client.get(f"{TRACKER}/items", params={"number": number}).json()
        assert [item["title"] for item in one] == titles
    counts = client.get(f"{TRACKER}/counts").json()
    assert (counts["sources"], counts["milestones"], counts["open_items"]) == (1, 1, 1)
    # How far the sync has read is its own business.
    (source,) = client.get(f"{TRACKER}/sources").json()
    assert "cursor" not in source


def test_what_cannot_be_done_says_why(
    authenticated_client: TestClient, repo: FakeRepo, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = as_admin(authenticated_client)
    assert client.post(f"{TRACKER}/sources/999/sync").status_code == 404

    source_id = _add(client)
    repo.refuse = 401
    refused = client.post(f"{TRACKER}/sources/{source_id}/sync")
    assert refused.status_code == 502 and "refused" in refused.json()["detail"]
    monkeypatch.setattr(settings, "TRACKER_GITHUB_REPOS", REPO)
    assert client.delete(f"{TRACKER}/sources/{source_id}").status_code == 409


@with_sign_in
def test_a_stranger_reads_nothing(client: TestClient) -> None:
    """The tracker holds what the operator's token can read, private repos
    included."""
    for path in ("counts", "milestones", "items"):
        assert client.get(f"{TRACKER}/{path}").status_code == 401


def test_a_change_is_proposed_and_made_over_the_queues_own_routes(
    authenticated_client: TestClient, repo: FakeRepo, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = as_admin(authenticated_client)
    run_by_admins(monkeypatch)
    repo.issues = [issue(1, "Login is broken")]
    client.post(f"{TRACKER}/sources/{_add(client)}/sync")
    payload = {"source": REPO, "item": 1, "body": "Seen"}
    filed = client.post(
        "/api/v1/changes", json={"change_type": "tracker.comment", "payload": payload}
    )
    assert filed.status_code == 200, filed.text
    assert repo.made == []
    done = client.post(f"/api/v1/changes/{filed.json()['id']}/approve").json()
    assert done["status"] == "approved" and "issues/1" in done["note"]
    assert repo.made == [("POST", "/issues/1/comments", {"body": "Seen"})]


@pytest.mark.skipif(
    find_spec("app.models.user") is not None, reason="the queue asks for an admin"
)
def test_with_no_sign_in_a_change_is_the_dev_builds_alone(
    app: FastAPI, client: TestClient, repo: FakeRepo
) -> None:
    """What a stranger could otherwise do: write with the app's own token."""
    repo.issues = [issue(1, "Login is broken")]
    here = at_localhost(app)
    client = as_admin(client)
    client.post(f"{TRACKER}/sources/{_add(client)}/sync")
    change = {
        "change_type": "tracker.comment",
        "payload": {"source": REPO, "item": 1, "body": "Spam"},
    }
    filed = here.post("/api/v1/changes", json=change)
    assert filed.status_code == 200, filed.text
    card = filed.json()["id"]
    refused = [
        client.post("/api/v1/changes", json=change),
        client.post(f"/api/v1/changes/{card}/approve"),
        client.post(f"/api/v1/changes/{card}/reject"),
    ]
    if find_spec("app.components.web_frontend") is not None:
        refused += [
            client.post("/partials/changes/kind/tracker.comment/approve"),
            client.post(f"/partials/changes/{card}/approve"),
        ]
    assert {r.status_code for r in refused} == {403}
    assert repo.made == []


async def test_a_repo_being_read_is_not_read_twice(
    authenticated_client: TestClient, repo: FakeRepo, async_db_session: AsyncSession
) -> None:
    client = as_admin(authenticated_client)
    source_id = _add(client)
    await being_read(async_db_session)

    under_way = client.post(f"{TRACKER}/sources/{source_id}/sync")
    assert under_way.status_code == 409 and "once more" in under_way.json()["detail"]


def test_what_changes_on_github_is_here_once_it_says_so(
    client: TestClient,
    repo: FakeRepo,
    handed: list[tuple[str, int]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Through the one door, signed as GitHub signs it: the repo's source is
    queued to be read, another repo's event does nothing."""
    monkeypatch.setattr(settings, "GITHUB_WEBHOOK_SECRET", SECRET)
    monkeypatch.setattr(settings, "TRACKER_GITHUB_REPOS", REPO)

    def says(delivery: str, repo: str) -> int:
        body = json.dumps({"action": "closed", "repository": {"full_name": repo}})
        answer = client.post(
            "/api/v1/webhooks/github",
            content=body,
            headers={
                "X-GitHub-Event": "issues",
                "X-GitHub-Delivery": delivery,
                "X-Hub-Signature-256": signature(body.encode()),
            },
        )
        assert answer.status_code == 202, answer.text
        return answer.json()["handed"]

    assert (says("d1", "Acme/App"), says("d1", "Acme/App")) == (1, 0)
    assert says("d2", "acme/other") == 0
    assert [name for name, _ in handed] == ["sync_tracker_for"]
