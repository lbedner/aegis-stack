"""The app answers, and serves what is mounted on it."""

from fastapi.testclient import TestClient


def test_health_endpoint(client: TestClient) -> None:
    """The liveness probe: 200 whatever its components are doing."""
    response = client.get("/health/")
    assert response.status_code == 200
    body = response.json()
    assert (body["healthy"], body["status"], body["components"]) == (
        True,
        "healthy",
        {},
    )
    assert body["timestamp"]


def test_flet_app_mount(client: TestClient) -> None:
    """The Flet frontend is mounted at /dashboard."""
    assert client.get("/dashboard").status_code == 200
