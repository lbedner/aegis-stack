"""htmx runtime configuration as the browser receives it.

Read back from the ``htmx-config`` meta tag on a real page and evaluated
the way htmx does (first ``responseHandling`` rule whose ``code`` regex
matches the status wins), so these pin behaviour, not a JSON string.
"""

import json
import re
from typing import Any

import pytest

from tests.web.dom import one, select


@pytest.fixture
def page(shell: str) -> str:
    return shell


@pytest.fixture
def config(page: str) -> dict[str, Any]:
    return json.loads(one(page, 'meta[name="htmx-config"]').get("content") or "")


@pytest.mark.parametrize(
    ("status", "swaps", "errors"),
    [
        (200, True, False),
        (204, False, False),
        # Pattern 1: a 422 carries the re-rendered form and must land.
        (422, True, False),
        (404, False, True),
        # A 500 body is a traceback page, never content; the global
        # ``htmx:responseError`` listener turns it into a toast instead.
        (500, False, True),
    ],
)
def test_what_is_swapped_in_and_what_raises_the_error_event(
    config: dict[str, Any], status: int, swaps: bool, errors: bool
) -> None:
    """The first rule matching is htmx's (``RegExp.test`` semantics)."""
    rule = next(
        r for r in config["responseHandling"] if re.search(r["code"], str(status))
    )
    assert (rule["swap"], rule.get("error", False)) == (swaps, errors)


class TestSettling:
    def test_no_attribute_settling(self, config: dict[str, Any]) -> None:
        """htmx's settle step copies ``class``/``style`` from the old element
        onto a swapped one with the same id, which wipes whatever Alpine's
        ``x-show`` just set. Nothing here animates on settle."""
        assert config["attributesToSettle"] == []


class TestHistory:
    def test_snapshots_stay_disabled(self, config: dict[str, Any]) -> None:
        """Restoring an Alpine-expanded DOM duplicates the page; a history
        miss must be a clean full load instead."""
        assert config["historyCacheSize"] == 0
        assert config["refreshOnHistoryMiss"] is True


class TestExtensions:
    def test_sse_extension_loads_after_htmx_core(self, page: str) -> None:
        """Pattern 5 needs ``hx-ext="sse"``; the extension registers itself
        against a global htmx must already have defined."""
        srcs = [s.get("src") or "" for s in select(page, "head script[src]")]
        core = next(i for i, s in enumerate(srcs) if "htmx.org@" in s)
        sse = next(i for i, s in enumerate(srcs) if "htmx-ext-sse@" in s)
        assert core < sse
