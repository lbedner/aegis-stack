"""Where the dashboard may make an operator's change: its own address, the
one the browser opened it at (as htmx's pages are judged), since it calls
the API from inside its own process (``OWN_API``), at a loopback name. Its
client names that page as its ``Origin``, so the API refuses a change from
it where it refuses a browser's (``refusal_at``)."""

from importlib.util import find_spec

import pytest

from app.components.frontend.core.changes import (
    OWN_API,
    dashboard_client,
    page_refusal,
)
from app.core.config import settings
from app.services.shared.deps import NO_AUTH_REFUSAL, refusal_at
from tests.components.frontend._fakes import FakePage

pytestmark = pytest.mark.skipif(
    find_spec("app.services.auth") is not None, reason="with auth: admins only"
)


LOCAL = "http://localhost:8001/dashboard"
LAN = "http://192.168.1.20:8001/dashboard"


def _asked(page: FakePage) -> str | None:
    """What the API says to a change the dashboard on ``page`` sends."""
    client = dashboard_client(page)
    return refusal_at(f"{client.base_url}/api/v1/x", client.origin)


def test_the_dashboard_calls_its_own_process() -> None:
    assert OWN_API == f"http://localhost:{settings.PORT}"


@pytest.mark.parametrize(
    ("url", "refused"),
    # A page with no address names none: ``null``, as a browser sends for
    # a page it will not name.
    [(LOCAL, None), (LAN, NO_AUTH_REFUSAL), (None, NO_AUTH_REFUSAL)],
    ids=["localhost", "the lan", "nowhere"],
)
def test_the_page_is_told_what_the_api_will_answer(
    url: str | None, refused: str | None
) -> None:
    page = FakePage(url=url)
    assert page_refusal(page) == refused
    assert _asked(page) == refused


def test_a_deployed_build_may_not_even_at_localhost(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "BUILD_ID", "abc1234")
    assert page_refusal(FakePage(url=LOCAL)) == NO_AUTH_REFUSAL


def test_with_no_page_to_ask_it_may_not() -> None:
    assert page_refusal(None) == NO_AUTH_REFUSAL


def test_its_client_names_its_page() -> None:
    assert dashboard_client(FakePage(url=LAN)).origin == "http://192.168.1.20:8001"
