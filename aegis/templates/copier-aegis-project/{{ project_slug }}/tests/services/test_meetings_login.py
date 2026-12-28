"""The bot's Google sign-in (``meetings.domains.bot.login``): kept as a secret, and put
on the browser the bot joins with, so Meet lets it in as that account."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from app.cli import meetings as meetings_cli
from app.core import secrets
from app.core.config import settings
from app.services.meetings.domains.accounts.service import login_secret_for
from app.services.meetings.domains.bot import login, meet
from app.services.meetings.domains.bot.login import CALENDAR, LOGIN, signed_in
from app.services.meetings.models import BotAccount
from tests._cli import invoke
from tests._meetings import MEET
from tests._secret_settings import use_store
from tests._session import opens

STATE = {
    "cookies": [{"name": "SID", "value": "x", "domain": ".google.com", "path": "/"}],
    "origins": [],
}


class FakeBrowser:
    """The browser, its context and its page in one: what each was given."""

    def __init__(self) -> None:
        self.storage_state: Any = "never asked"
        self.permissions: list[str] = []
        self.visited: list[str] = []

    async def new_context(
        self, storage_state: Any = None, permissions: list[str] | None = None
    ) -> "FakeBrowser":
        self.storage_state = storage_state
        self.permissions = permissions or []
        return self

    async def new_page(self) -> "FakeBrowser":
        return self

    async def goto(self, url: str, **kwargs: Any) -> None:
        self.visited.append(url)


@pytest.fixture
def browser(monkeypatch: pytest.MonkeyPatch) -> FakeBrowser:
    fake = FakeBrowser()

    @asynccontextmanager
    async def connect(args: list[str]) -> AsyncIterator[FakeBrowser]:
        yield fake

    monkeypatch.setattr(meet, "connect", connect)
    return fake


@pytest.mark.parametrize("state", [STATE, None], ids=["signed-in", "guest"])
async def test_the_bot_joins_with_the_stored_login_if_any(
    state: dict[str, Any] | None,
    browser: FakeBrowser,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = use_store(monkeypatch)
    if state:
        store.values[LOGIN] = json.dumps(state)

    async with meet.open_meet(MEET):
        pass

    assert browser.storage_state == state
    assert browser.visited == [MEET]
    # Its card and voice are its camera and mic, granted before Meet asks:
    # without them it joined with both off.
    assert browser.permissions == ["camera", "microphone"]


def test_only_a_google_session_counts_as_signed_in() -> None:
    """Chrome closed before the sign-in finished keeps Google's visitor
    cookies, never its session one: nothing worth keeping."""
    visitor = {"name": "NID", "value": "x", "domain": ".google.com", "path": "/"}

    assert signed_in(STATE)
    assert not signed_in({"cookies": [visitor], "origins": []})


@pytest.mark.parametrize(
    ("said", "still"),
    [
        ({}, True),
        ({"expires": -1}, True),  # when Chrome closes
        ({"expires": 101}, True),
        ({"expires": 100}, False),
        ({"expires": 0}, False),
        ({"domain": ".example.com"}, False),
        ({"domain": ".notgoogle.com"}, False),
        ({"domain": "accounts.google.com"}, True),
        ({"domain": "google.com"}, True),
    ],
)
def test_a_session_is_googles_and_not_over(said: dict[str, Any], still: bool) -> None:
    cookies = [STATE["cookies"][0] | said]

    assert signed_in({"cookies": cookies}, now=100) is still


@pytest.mark.parametrize(
    ("there", "on_path", "found"),
    [
        ("/opt/chrome", None, "/opt/chrome"),
        (None, "/usr/bin/chromium", "/usr/bin/chromium"),
        (None, None, None),
    ],
)
def test_chrome_is_found_where_it_is_or_on_the_path(
    monkeypatch: pytest.MonkeyPatch,
    there: str | None,
    on_path: str | None,
    found: str | None,
) -> None:
    monkeypatch.setattr(
        login, "CHROMES", ("/nowhere/chrome", "/opt/chrome", "chromium")
    )
    monkeypatch.setattr(Path, "exists", lambda path: str(path) == there)
    monkeypatch.setattr(
        login.shutil, "which", lambda name: on_path if name == "chromium" else None
    )

    assert login.find_chrome() == found


@pytest.mark.parametrize(
    ("exited", "kept", "refusal"),
    [
        (None, STATE, None),
        (None, {"cookies": []}, "No Google sign-in"),
        (3, STATE, "exited"),
    ],
    ids=["signed-in", "closed-before", "will-not-open"],
)
async def test_the_sign_in_is_read_from_the_profile_it_was_made_in(
    monkeypatch: pytest.MonkeyPatch,
    exited: int | None,
    kept: dict[str, Any],
    refusal: str | None,
) -> None:
    """A person signs in in a plain Chrome; reopened on the same profile,
    out of sight, it is asked over the port it wrote there."""
    opened: list[list[str]] = []
    closed: list[bool] = []

    def chrome(args: list[str], **_: Any) -> SimpleNamespace:
        opened.append(args)
        port = Path(args[1].removeprefix("--user-data-dir=")) / "DevToolsActivePort"
        if "--headless=new" in args:
            port.write_text("5123\n/devtools/browser/x")
        return SimpleNamespace(
            poll=lambda: exited,
            returncode=exited,
            terminate=lambda: closed.append(True),
            wait=lambda: 0,
        )

    context = SimpleNamespace(storage_state=AsyncMock(return_value=kept))
    connect = AsyncMock(return_value=SimpleNamespace(contexts=[context]))

    @asynccontextmanager
    async def playwright() -> AsyncIterator[SimpleNamespace]:
        yield SimpleNamespace(chromium=SimpleNamespace(connect_over_cdp=connect))

    monkeypatch.setattr(login, "async_playwright", playwright)
    for way in ("run", "Popen"):
        monkeypatch.setattr(login.subprocess, way, chrome)

    if refusal:
        with pytest.raises(login.LoginError, match=refusal):
            await login.capture_login("chrome")
    else:
        assert await login.capture_login("chrome") == kept
        connect.assert_awaited_once_with("http://127.0.0.1:5123")

    [by_hand, read] = opened
    assert by_hand[:2] == read[:2] and by_hand[0] == "chrome"
    assert not [flag for flag in by_hand if "debugging" in flag or "headless" in flag]
    assert closed == [True]


def _agents_kept(monkeypatch: pytest.MonkeyPatch) -> list[BotAccount]:
    """The agents ``meetings login`` keeps, as it asked for them."""
    kept: list[BotAccount] = []

    async def keep_agent(
        db: Any, name: str, display_name: str | None, email: str | None
    ) -> BotAccount:
        kept.append(
            BotAccount(
                name=name,
                display_name=display_name or "Notetaker",
                email=email,
                login_secret=login_secret_for(name),
            )
        )
        return kept[-1]

    monkeypatch.setattr(meetings_cli, "get_async_session", opens(None))  # type: ignore[arg-type]
    monkeypatch.setattr(meetings_cli, "keep_agent", keep_agent)
    return kept


def test_login_keeps_the_sign_in(monkeypatch: pytest.MonkeyPatch) -> None:
    store = use_store(monkeypatch)
    _agents_kept(monkeypatch)

    async def signed_in_chrome(chrome: str) -> dict[str, Any]:
        return STATE

    monkeypatch.setattr(meetings_cli, "capture_login", signed_in_chrome)

    result = invoke(["meetings", "login", "--chrome", "chrome"])

    assert result.exit_code == 0, result.output
    assert json.loads(store.values[LOGIN]) == STATE


async def test_the_bot_joins_with_an_agents_own_sign_in(
    browser: FakeBrowser, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = use_store(monkeypatch)
    store.values[f"{LOGIN}__WORK"] = json.dumps(STATE)

    async with meet.open_meet(MEET, login=f"{LOGIN}__WORK"):
        pass

    assert browser.storage_state == STATE


def test_login_keeps_each_agents_sign_in_under_its_own_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A new agent is made by signing it in; the first keeps its own."""
    store = use_store(monkeypatch)
    store.values[LOGIN] = "the first agent's"
    kept = _agents_kept(monkeypatch)

    async def signed_in_chrome(chrome: str) -> dict[str, Any]:
        return STATE

    monkeypatch.setattr(meetings_cli, "capture_login", signed_in_chrome)
    args = ["--name", "Work Notes", "--email", "notes@work.example"]

    result = invoke(["meetings", "login", "--agent", "work", *args, "--chrome", "c"])

    assert result.exit_code == 0, result.output
    [work] = kept
    assert (work.name, work.display_name) == ("work", "Work Notes")
    assert work.email == "notes@work.example"
    assert json.loads(store.values[f"{LOGIN}__WORK"]) == STATE
    assert store.values[LOGIN] == "the first agent's"


def test_an_agent_named_so_it_cannot_be_typed_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_store(monkeypatch)
    kept = _agents_kept(monkeypatch)

    result = invoke(["meetings", "login", "--agent", "Not A Name", "--chrome", "c"])

    assert result.exit_code == 1
    assert "lowercase" in result.output and not kept


def test_a_sign_in_it_cannot_keep_is_refused_before_chrome_opens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Set in .env, which wins: nobody is sent to sign in for nothing."""
    use_store(monkeypatch)
    monkeypatch.setitem(settings.__dict__, LOGIN, json.dumps(STATE))
    opened: list[str] = []

    async def chrome_opened(chrome: str) -> dict[str, Any]:
        opened.append(chrome)
        return STATE

    monkeypatch.setattr(meetings_cli, "capture_login", chrome_opened)

    result = invoke(["meetings", "login", "--chrome", "chrome"])

    assert result.exit_code == 1
    assert ".env" in result.output
    assert not opened


async def test_each_agents_calendar_is_kept_as_a_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An agent's calendar address (Google's secret iCal address) reads
    everything on it, so it is kept like the agent's sign-in: the first
    agent's under ``CALENDAR``, another's under ``CALENDAR__<NAME>``."""
    store = use_store(monkeypatch)
    feed = "https://calendar.google.com/calendar/ical/x/private-y/basic.ics"

    await secrets.put(CALENDAR, feed, actor="test")
    await secrets.put(f"{CALENDAR}__WORK", feed, actor="test")

    assert store.values[CALENDAR] == feed
    assert await secrets.get(f"{CALENDAR}__WORK") == feed
