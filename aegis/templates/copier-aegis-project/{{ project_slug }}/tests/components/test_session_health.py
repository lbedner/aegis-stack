"""A dashboard page's background loops, and what ends them: the control tree
they share gone out of step (Flet's own message is what says so), the tab
closed, or the server process behind it replaced."""

import asyncio
from typing import Any
from unittest.mock import MagicMock

import flet as ft
import pytest

from app.components.frontend.core.session_health import (
    BOOT_ID,
    BOOT_ID_KEY,
    SessionLoops,
    is_tree_corruption,
    page_is_connected,
    reload_if_server_restarted,
)
from tests.components.frontend._fakes import FakeStorage

CORRUPT = AssertionError("_process_remove_command: control with ID 'None' not found.")


class Storage(FakeStorage):
    """A tab's client storage, holding the boot id it was stamped with, and
    what is written to it."""

    def __init__(self, boot_id: str | None) -> None:
        super().__init__({BOOT_ID_KEY: boot_id} if boot_id else None)
        self.writes: list[tuple[str, str]] = []

    async def set_async(self, key: str, value: str) -> bool:
        self.writes.append((key, value))
        return await super().set_async(key, value)


class Broken(Storage):
    async def get_async(self, key: str) -> str | None:
        raise RuntimeError("client storage unavailable")


class Tab:
    """A page as far as its health goes: its storage, and the reloads it
    was told."""

    def __init__(self, storage: Storage | None = None) -> None:
        self.client_storage = storage
        self.reloaded: list[str] = []

    def launch_url(self, url: str, **_: object) -> None:
        self.reloaded.append(url)


@pytest.mark.parametrize(
    ("error", "corrupt"),
    [
        (CORRUPT, True),
        (AssertionError("something else"), False),
        (RuntimeError("_process_remove_command"), False),
        (RuntimeError("timeout"), False),
    ],
    ids=["desynced tree", "another assertion", "another type", "ordinary"],
)
async def test_only_a_desynced_tree_ends_a_loop(
    error: Exception, corrupt: bool
) -> None:
    assert is_tree_corruption(error) is corrupt
    assert await SessionLoops(Tab(), lambda: True).fatal(error) is corrupt


async def test_one_corrupt_tree_stops_every_loop_and_reloads_the_tab_once() -> None:
    """A page runs several loops on one tree. Each caught the corruption for
    itself: the worker modal's flush logged it ten times a second and the SSE
    listener reconnected every five, both forever, since a session that came
    back across a webserver restart IS connected. Its tree is what broke."""
    page = Tab()
    loops = SessionLoops(page, lambda: True)
    assert loops.alive() is True

    for _ in range(3):
        await loops.fatal(CORRUPT)

    assert loops.alive() is False
    assert page.reloaded == ["/dashboard/"]


@pytest.mark.parametrize(
    "seen",
    [
        [(True, 0, True)],
        [(False, 0, True), (False, 29, True), (False, 31, False)],
        # Back in between: the window starts again.
        [(False, 0, True), (True, 10, True), (False, 35, True)],
    ],
    ids=["connected", "gone", "back in between"],
)
def test_a_disconnect_is_tolerated_for_a_time_not_a_number_of_looks(
    seen: list[tuple[bool, int, bool]],
) -> None:
    """Counted in looks, thirty were three seconds for the 0.1s flush and
    fifteen minutes for the 30s refresh. Each is whether the page is
    connected, when it is asked, and whether it is still alive."""
    connected = [True]
    loops = SessionLoops(object(), lambda: connected[0])

    for up, now, alive in seen:
        connected[0] = up
        assert loops.alive(now=now) is alive, now


@pytest.mark.parametrize(
    ("storage", "stamped", "reloaded", "writes"),
    [
        # Stamped as it is sent off, or each reconnect after it reloads again.
        (Storage, "a-webserver-that-is-gone", True, [(BOOT_ID_KEY, BOOT_ID)]),
        (Storage, None, False, [(BOOT_ID_KEY, BOOT_ID)]),  # a fresh tab is stamped
        (Storage, BOOT_ID, False, []),  # every reconnect to one process
        (Broken, None, False, []),  # it never blocks a connect
    ],
    ids=["from another process", "fresh", "from this process", "unreadable"],
)
async def test_a_tab_that_predates_this_process_is_reloaded_as_it_connects(
    storage: type[Storage],
    stamped: str | None,
    reloaded: bool,
    writes: list[tuple[str, str]],
) -> None:
    """Its tree is out of step already, before some later ``update()``
    raises and says so."""
    kept = storage(stamped)
    page = Tab(kept)

    assert await reload_if_server_restarted(page) is reloaded
    assert page.reloaded == ["/dashboard/"] * reloaded
    assert kept.writes == writes


class TestAClosedTabReadsDisconnected:
    """Flet's disconnect sets an expiry and keeps the connection object.

    ``Page._disconnect`` records ``expires_at`` and fires the event; the
    connection is only dropped when the session is deleted, an hour later by
    default. A check on the connection object therefore read a closed tab as
    connected for that hour, the disconnect grace never started, and every
    loop kept polling a page nobody had open - which also held a granian
    worker open across a reload. These drive a real ``Page`` through Flet's
    own lifecycle rather than a stand-in, so the check cannot drift from it.
    """

    @pytest.fixture
    async def page(self) -> Any:
        return ft.Page(MagicMock(), "session", asyncio.get_running_loop())

    async def test_an_open_tab_is_connected(self, page: Any) -> None:
        assert page_is_connected(page) is True

    async def test_a_closed_tab_is_disconnected_until_it_comes_back(
        self, page: Any
    ) -> None:
        await page._disconnect(3600)
        assert page_is_connected(page) is False

        await page._connect(MagicMock())
        assert page_is_connected(page) is True

    async def test_a_deleted_session_is_disconnected(self, page: Any) -> None:
        await page._disconnect(0)
        page._close()

        assert page_is_connected(page) is False

    def test_no_page_is_disconnected(self) -> None:
        assert page_is_connected(None) is False
