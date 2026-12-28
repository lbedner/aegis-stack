"""The tracker over HTTP: a repo is added, synced and read back."""

from fastapi.testclient import TestClient
import pytest

from app.core.config import settings
from tests._audit import as_admin
from tests._crud import AnOperators, Creates, Deletes, with_sign_in
from tests._tracker import REPO, FakeRepo, issue, milestone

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
