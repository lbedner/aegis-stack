"""The extraction surface: kick it off, then read pages back."""

from fastapi.testclient import TestClient
import pytest

from app.components.backend.api.documents import pages
from app.core.storage import FilesystemStorage
from app.services.documents.domains.extraction import dispatch
from tests._jobs import wait_for_job
from tests._pdf import pdf_bytes


@pytest.fixture(autouse=True)
def _storage(files: FilesystemStorage, monkeypatch: pytest.MonkeyPatch) -> None:
    # No model in the test process: scans come back unread, deterministically.
    async def _no_vision() -> None:
        return None

    monkeypatch.setattr(pages, "vision_reader", _no_vision)
    # No worker in a test process: the background path runs in-process here
    # whatever the stack ships.
    monkeypatch.setattr(pages, "start_extraction", dispatch.start_extraction_in_process)


def _upload(client: TestClient, texts: list[str], title: str) -> int:
    # The title rides in the text so two tests never dedupe onto one row.
    texts = [f"{text} for {title}" if text else "" for text in texts]
    created = client.post(
        "/api/v1/documents",
        files={"file": (f"{title}.pdf", pdf_bytes(texts), "application/pdf")},
        data={"title": title, "kind": "letter"},
    )
    assert created.status_code in (200, 201)
    return int(created.json()["id"])


def test_a_document_is_read_a_page_at_a_time(
    authenticated_app_client: TestClient,
) -> None:
    client = authenticated_app_client
    at = f"/api/v1/documents/{_upload(client, ['Alpha page with text', ''], 'Mixed')}"

    extracted = client.post(f"{at}/extract")
    listed = client.get(f"{at}/pages").json()
    page = client.get(f"{at}/pages/1")
    image = client.get(f"{at}/pages/1/image")
    missing = client.get(f"{at}/pages/7")

    assert extracted.status_code == 200
    assert (extracted.json()["read"], extracted.json()["unread"]) == (1, 1)
    assert [(p["page_number"], p["status"]) for p in listed] == [
        (1, "read"),
        (2, "unread"),
    ]
    # The list says how each page went, not what it says.
    assert "text" not in listed[0] and listed[0]["has_image"] is True
    assert page.status_code == 200 and "Alpha" in page.json()["text"]
    assert image.status_code == 200
    assert image.headers["content-type"] == "image/png"
    assert image.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert missing.status_code == 404


def test_background_returns_a_job(authenticated_app_client: TestClient) -> None:
    client = authenticated_app_client
    doc_id = _upload(client, ["Alpha page with text"], "Job")

    response = client.post(f"/api/v1/documents/{doc_id}/extract?background=true")

    assert response.status_code == 202
    # Drive the job to its end here: the runner's task only advances while the
    # client is inside a request, and a job left running would hold the shared
    # test database into the next test.
    body = wait_for_job(client, response.json()["job_id"])
    assert body["status"] == "done", body
    assert body["result"]["read"] == 1
