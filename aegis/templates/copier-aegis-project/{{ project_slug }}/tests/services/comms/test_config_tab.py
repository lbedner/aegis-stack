"""Both configuration tabs edit the same way, so they share one base.

``EmailTab`` and ``TwilioTab`` each carried a byte-identical
``_build_content`` / ``_toggle_edit_mode`` / ``_cancel_edit`` and the
same six lines of constructor before them. Two copies of a contract is
two places for it to drift: a fix to how cancel behaves would land on
one tab and not the other.

What the base owns is the edit-mode contract itself - which mode the
tab is in, and that changing it rebuilds. What goes in each mode stays
with the tab that knows its own fields.
"""

from __future__ import annotations

import pytest

from app.components.frontend.dashboard.modals.comms_modal import EmailTab, TwilioTab
from app.components.frontend.dashboard.modals.comms_modal.config_tab import (
    EditableConfigTab,
)
from tests.components.frontend._fakes import FakePage

METADATA = {
    "resend_from_email": "noreply@example.com",
    "twilio_phone_number": "+15551234567",
}

TABS = [EmailTab, TwilioTab]


@pytest.mark.parametrize("tab_class", TABS)
class TestTheEditModeContract:
    def test_toggling_goes_into_edit_mode_and_back(self, tab_class: type) -> None:
        """It rebuilds each time: a tab that flips the flag and does not
        shows the old mode's controls."""
        tab = tab_class(METADATA)
        modes, contents = [tab._edit_mode], [tab.content]
        for _ in range(2):
            tab._toggle_edit_mode()
            modes.append(tab._edit_mode)
            contents.append(tab.content)

        assert modes == [False, True, False]
        assert len({id(content) for content in contents}) == 3

    async def test_cancelling_returns_to_view_mode(self, tab_class: type) -> None:
        """Cancel is not a toggle: from edit mode it must land in view
        mode, and from view mode it must stay there."""
        tab = tab_class(METADATA)
        tab._toggle_edit_mode()

        await tab._cancel_edit()
        landed = tab._edit_mode
        await tab._cancel_edit()

        assert (landed, tab._edit_mode) == (False, False)

    def test_it_is_one_contract_and_not_two(self, tab_class: type) -> None:
        assert issubclass(tab_class, EditableConfigTab)


class _API:
    def __init__(self, status: int = 200) -> None:
        self.calls: list[tuple[str, str, object]] = []
        self.status = status

    async def request_with_status(
        self, method: str, endpoint: str, json: dict[str, str] | None = None
    ) -> tuple[int, object]:
        self.calls.append((method, endpoint, json))
        if self.status != 200:
            return self.status, {"detail": "RESEND_API_KEY is set in .env, which wins"}
        return (204, None) if method == "DELETE" else (200, {"check": None})


@pytest.fixture
def store_on(monkeypatch: pytest.MonkeyPatch) -> _API:
    """A writable secrets store: credentials go to it, through the API."""
    from types import SimpleNamespace

    from app.components.frontend.dashboard.modals.comms_modal import config_tab
    from app.core import secrets

    api = _API()
    monkeypatch.setattr(secrets, "writable", lambda: True)
    monkeypatch.setattr(
        config_tab, "get_session_state", lambda page: SimpleNamespace(api_client=api)
    )
    return api


class TestSavingWithTheSecretsStore:
    async def test_credentials_go_to_the_store_not_env(
        self, store_on: _API, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        tab = EmailTab(METADATA)
        monkeypatch.setattr(
            tab, "_env_service", None
        )  # any .env write would fail loudly
        tab._page_ref = FakePage()
        saved = await tab._save_credentials(
            {"RESEND_API_KEY": "re_new_key_0123", "RESEND_FROM_EMAIL": ""}
        )
        assert saved
        assert (
            "PUT",
            "/api/v1/secrets/RESEND_API_KEY",
            {"value": "re_new_key_0123"},
        ) in store_on.calls
        assert ("DELETE", "/api/v1/secrets/RESEND_FROM_EMAIL", None) in store_on.calls

    async def test_a_refused_credential_stops_the_save(self, store_on: _API) -> None:
        store_on.status = 409
        tab = EmailTab(METADATA)
        page = FakePage()
        opened: list[object] = []
        page.open = opened.append  # type: ignore[attr-defined]
        tab._page_ref = page
        assert not await tab._save_credentials({"RESEND_API_KEY": "re_new_key_0123"})
        assert opened  # the refusal is shown

    def test_editing_is_offered_wherever_the_store_takes_writes(
        self, store_on: _API
    ) -> None:
        assert EmailTab(METADATA)._can_edit
