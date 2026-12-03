"""Making a new stack over HTTP (``/api/v1/stack-menu``): the menu, one
part, and a selection checked, as the ``stack_menu`` tool answers each."""

from fastapi.testclient import TestClient

from tests._audit import as_admin, as_stranger

URL = "/api/v1/stack-menu"


def test_the_menu_a_part_and_a_part_there_is_not(client: TestClient) -> None:
    admin = as_admin(client)
    menu = admin.get(URL).json()
    assert any(part["name"] == "ai" for part in menu["services"])
    assert admin.get(f"{URL}/parts/ai").json()["title"]
    assert admin.get(f"{URL}/parts/nope").status_code == 404


def test_a_selection_checked(client: TestClient) -> None:
    admin = as_admin(client)
    built = admin.get(f"{URL}/check", params={"services": "ai[sqlite]"}).json()
    assert "database[sqlite]" in built["components"] and " init " in built["command"]
    blocked = admin.get(
        f"{URL}/check", params={"components": "redis", "services": "auth"}
    ).json()
    assert blocked["missing"] == ["database"] and blocked["rules"]


def test_anyone_else_is_refused(client: TestClient) -> None:
    assert as_stranger(client).get(URL).status_code == 403
