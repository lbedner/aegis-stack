"""The document store's HTTP surface.

Upload is idempotent because storage keys are content-derived, which is
the property a retrying client depends on: the same file twice is one
document, not two.
"""

from typing import Any

from fastapi.testclient import TestClient
from httpx import Response
import pytest

from tests._crud import Body, Creates, Deletes, Lists, Reads, Updates, with_sign_in
from tests._session import in_turn

DOCUMENTS = "/api/v1/documents"


def _file(client: TestClient, data: bytes, **form: str) -> dict[str, Any]:
    """``data``, filed: its document."""
    answer = client.post(DOCUMENTS, data=form, files={"file": ("scan.pdf", data)})
    assert answer.status_code == 201, answer.text
    return answer.json()


def _titles(client: TestClient, **asked: str | bool) -> set[str]:
    listed = client.get(DOCUMENTS, params=asked).json()
    assert listed["total"] == len(listed["items"])
    return {document["title"] for document in listed["items"]}


class TestUploads(Creates, Lists, Reads, Updates, Deletes):
    path = DOCUMENTS
    needs = {"file": b"%PDF-1.7 scan"}
    takes = {
        "title": "Renewal request",
        "kind": "letter",
        "note": "Due Sep 8",
        "channel": "mail",
    }
    refuses = ({"kind": "invoice-ish"},)
    hides = ("file",)
    filters = ("kind", "channel")
    another = {"file": b"%PDF-1.7 another"}
    changes = {
        "title": "Renewed",
        "kind": "form",
        "note": "Done",
        "channel": "email",
        "document_date": "2026-08-27",
    }

    def send(self, caller: TestClient, at: str, body: Body) -> Response:
        form = {name: value for name, value in body.items() if name != "file"}
        file = {"file": ("scan.pdf", body["file"])} if "file" in body else None
        return caller.post(at, data=form, files=file)

    def test_the_bytes_come_back_as_they_were_sent(self, caller: TestClient) -> None:
        at, _, made = self._whole(caller)

        content = caller.get(f"{at}/content")

        assert content.status_code == 200
        assert content.content == self.needs["file"]
        assert made["storage_key"].startswith("sha256/")
        assert made["byte_size"] == len(self.needs["file"])

    def test_the_same_file_again_is_the_same_document(self, caller: TestClient) -> None:
        """The UI tells the user "already stored" instead of pretending a
        second copy landed - the status code is how it knows."""
        first, second = [self.send(caller, self.path, self._all) for _ in range(2)]

        assert (first.status_code, second.status_code) == (201, 200)
        assert first.json()["id"] == second.json()["id"]
        assert _titles(caller) == {self.takes["title"]}

    @with_sign_in
    @pytest.mark.parametrize(
        ("method", "part", "body"),
        [
            ("GET", "content", None),
            ("GET", "pages", None),
            ("GET", "pages/1", None),
            ("POST", "extract", None),
            ("POST", "tags", {"label": "mine"}),
            ("DELETE", "tags/estate", None),
        ],
    )
    def test_only_who_it_is_for_reaches_what_is_in_it(
        self, caller: TestClient, method: str, part: str, body: Body | None
    ) -> None:
        at, _, _ = self._whole(caller)
        caller.post(f"{at}/tags", json={"label": "estate"})

        answers = self._others(
            caller, lambda: caller.request(method, f"{at}/{part}", json=body)
        )

        assert answers == [401, 404]


def test_an_uploaded_page_never_runs_as_this_app(
    authenticated_client: TestClient,
) -> None:
    """Served inline as the type it was uploaded with: an SVG's or an HTML
    file's script would run on this app's origin, signed in."""
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    made = authenticated_client.post(
        DOCUMENTS, files={"file": ("a.svg", svg, "image/svg+xml")}
    ).json()

    response = authenticated_client.get(f"{DOCUMENTS}/{made['id']}/content")

    assert "sandbox" in response.headers["content-security-policy"]
    assert response.headers["x-content-type-options"] == "nosniff"


@in_turn
def test_a_tag_finds_what_has_it_until_it_is_taken_off(
    authenticated_client: TestClient,
) -> None:
    client = authenticated_client
    one, two, _ = [_file(client, t.encode(), title=t) for t in ("One", "Two", "Three")]
    at = f"{DOCUMENTS}/{one['id']}/tags"
    for tags, label in (
        (at, "medicaid"),
        (at, "medicaid"),
        (at, "2026"),
        (f"{DOCUMENTS}/{two['id']}/tags", "medicaid"),
    ):
        tagged = client.post(tags, json={"label": label})
        assert tagged.status_code == 200, tagged.text

    found = client.get(DOCUMENTS, params={"tag": "2026"}).json()
    counts = client.get(f"{DOCUMENTS}/tags").json()
    left, again = [client.delete(f"{at}/medicaid") for _ in range(2)]

    assert [(d["title"], d["tags"]) for d in found["items"]] == [
        ("One", ["2026", "medicaid"])
    ]
    assert counts == [
        {"label": "medicaid", "count": 2},
        {"label": "2026", "count": 1},
    ]
    assert (left.status_code, left.json()["tags"]) == (200, ["2026"])
    assert again.status_code == 404
    assert _titles(client, tag="medicaid") == {"Two"}


@in_turn
def test_a_protected_document_goes_only_by_its_exact_title(
    authenticated_client: TestClient,
) -> None:
    made = _file(authenticated_client, b"executed poa", title="Executed POA")
    at = f"{DOCUMENTS}/{made['id']}"
    authenticated_client.patch(at, json={"protected": True})
    confirms = [{}, {"confirm": "executed poa"}, {"confirm": "Executed POA"}]

    answers = [authenticated_client.delete(at, params=said) for said in confirms]

    assert [answer.status_code for answer in answers] == [409, 409, 204]


def test_a_newer_version_hides_the_one_it_replaces(
    authenticated_client: TestClient,
) -> None:
    client = authenticated_client
    draft, final = [_file(client, t.encode(), title=t) for t in ("Draft", "Final")]

    patched = client.patch(
        f"{DOCUMENTS}/{final['id']}", json={"supersedes_id": draft["id"]}
    )

    assert patched.json()["supersedes_id"] == draft["id"]
    assert _titles(client) == {"Final"}
    assert _titles(client, include_superseded=True) == {"Draft", "Final"}


def test_protected_cannot_be_unset_to_null(authenticated_client: TestClient) -> None:
    made = _file(authenticated_client, b"null protected")
    at = f"{DOCUMENTS}/{made['id']}"

    response = authenticated_client.patch(at, json={"protected": None})

    assert response.status_code == 400
    assert authenticated_client.get(at).json()["protected"] is False
