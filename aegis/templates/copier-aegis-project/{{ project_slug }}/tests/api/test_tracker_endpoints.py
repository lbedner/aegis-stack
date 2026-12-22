"""The tracker over HTTP: a repo is added, synced and read back."""

from fastapi.testclient import TestClient
import pytest

from app.core.config import settings
from tests._audit import as_admin
from tests._tracker import REPO, FakeRepo, issue, milestone

# Each test adds a source, syncs it and reads it back.
pytestmark = pytest.mark.queryspy(allow_n_plus_one=True)
TRACKER = "/api/v1/tracker"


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
    # How far the sync has read is its own business.
    (source,) = client.get(f"{TRACKER}/sources").json()
    assert "cursor" not in source

    assert client.delete(f"{TRACKER}/sources/{source_id}").status_code == 204
    assert client.get(f"{TRACKER}/sources").json() == []


def test_what_cannot_be_done_says_why(
    authenticated_client: TestClient, repo: FakeRepo, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = as_admin(authenticated_client)
    bad = client.post(f"{TRACKER}/sources", json={"location": "nonsense"})
    assert bad.status_code == 400
    assert client.post(f"{TRACKER}/sources/999/sync").status_code == 404
    assert client.delete(f"{TRACKER}/sources/999").status_code == 404

    source_id = _add(client)
    repo.refuse = 401
    refused = client.post(f"{TRACKER}/sources/{source_id}/sync")
    assert refused.status_code == 502 and "refused" in refused.json()["detail"]
    monkeypatch.setattr(settings, "TRACKER_GITHUB_REPOS", REPO)
    assert client.delete(f"{TRACKER}/sources/{source_id}").status_code == 409


def test_a_stranger_reads_and_changes_nothing(client: TestClient) -> None:
    """The tracker holds what the operator's token can read, private repos
    included."""
    pytest.importorskip("app.models.user")
    for path in ("sources", "milestones", "items"):
        assert client.get(f"{TRACKER}/{path}").status_code == 401
    assert client.post(f"{TRACKER}/sources", json={"location": REPO}).status_code == 401
