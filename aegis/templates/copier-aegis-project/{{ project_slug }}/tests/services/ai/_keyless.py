"""A provider that answers without a key: which of its models may be picked
with one and without, and what it says of having none. The same tests for
each: a provider says what is its own."""

from collections.abc import Awaitable, Callable, Iterator
from types import ModuleType, SimpleNamespace
from typing import Any, ClassVar
from unittest.mock import MagicMock

import httpx
import pytest

from app.core.config import settings

# What a catalog lists: each model's name and tier.
Listed = tuple[tuple[str, str], ...]


class AKeylessProvider:
    module: ClassVar[ModuleType]
    setting: ClassVar[str]
    # The module's own, as ``staticmethod``.
    resolve: Callable[[str | None], Awaitable[str]]
    key: Callable[[], Awaitable[str | None]]
    forget: Callable[[], None]
    # The catalog's answer, listing these.
    listing: Callable[[Listed], Any]
    # Each: the key set, the model asked for, what is listed, the pick.
    picks: ClassVar[tuple[tuple[str | None, str | None, Listed, str], ...]]
    # The pick with the catalog not reached, by the key set.
    fallbacks: ClassVar[dict[str | None, str]]
    # What the key reads as with none set.
    keyless: ClassVar[str | None] = None

    @pytest.fixture(autouse=True)
    def forgotten(self, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
        self.has_key(monkeypatch, None)
        yield
        self.forget()

    def has_key(self, monkeypatch: pytest.MonkeyPatch, key: str | None) -> None:
        """``key`` is set, and no model picked yet."""
        monkeypatch.setattr(settings, self.setting, key, raising=False)
        self.forget()

    def lists(
        self, monkeypatch: pytest.MonkeyPatch, listed: Listed | None
    ) -> list[httpx.Request]:
        """The catalog lists these, or None: is not reached. Returns the
        requests made of it."""
        asked: list[httpx.Request] = []

        def answer(request: httpx.Request) -> httpx.Response:
            asked.append(request)
            if listed is None:
                raise httpx.ConnectError("no network")
            return httpx.Response(200, json=self.listing(listed))

        client = httpx.Client(transport=httpx.MockTransport(answer))
        fake = SimpleNamespace(Client=lambda **_: client)
        monkeypatch.setattr(self.module, "httpx", fake)
        return asked

    async def test_the_model_a_key_may_use_is_picked(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for key, asked, listed, pick in self.picks:
            self.has_key(monkeypatch, key)
            self.lists(monkeypatch, listed)

            assert await self.resolve(asked) == pick, (key, asked, listed)

    async def test_with_no_catalog_it_has_a_model_still(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for key, fallback in self.fallbacks.items():
            self.has_key(monkeypatch, key)
            self.lists(monkeypatch, None)

            assert await self.resolve("auto") == fallback, key

    async def test_the_catalog_is_read_once(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        asked = self.lists(monkeypatch, self.picks[1][2])

        first, again = [await self.resolve("auto") for _ in range(2)]

        assert len(asked) == 1 and again == first == self.picks[1][3]

    async def test_a_key_that_is_set_is_used(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self.has_key(monkeypatch, "a-real-key")

        assert await self.key() == "a-real-key"

    async def test_with_no_key_it_says_so_once(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        noted = MagicMock()
        monkeypatch.setattr(self.module.logger, "info", noted)
        monkeypatch.setattr(self.module, "_keyless_noted", False)

        assert [await self.key(), await self.key()] == [self.keyless] * 2
        # Per process, not per request.
        noted.assert_called_once()
