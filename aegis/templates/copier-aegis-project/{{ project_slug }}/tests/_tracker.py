"""A GitHub repo the tracker tests write: its milestones and issues, answered
as GitHub answers (oldest change first, a page at a time, a 304 for a page
that has not changed)."""

import hashlib
from typing import Any

import httpx
import pytest

from app.core.config import settings
from tests._github import answering
from tests._secret_settings import use_store

REPO = "acme/app"
STAMP = "2026-12-{day:02d}T09:00:00Z"


def milestone(number: int, title: str, **fields: Any) -> dict[str, Any]:
    return {
        "number": number,
        "title": title,
        "description": None,
        "state": "open",
        "due_on": None,
        "html_url": f"https://github.com/{REPO}/milestone/{number}",
        "open_issues": 1,
        "closed_issues": 0,
        "created_at": STAMP.format(day=1),
        "updated_at": STAMP.format(day=1),
        "closed_at": None,
    } | fields


def issue(number: int, title: str, day: int = 1, **fields: Any) -> dict[str, Any]:
    """An issue last changed on ``day`` of the month."""
    return {
        "number": number,
        "title": title,
        "body": f"About {title}",
        "state": "open",
        "state_reason": None,
        "user": {"login": "ada"},
        "labels": [],
        "assignees": [],
        "milestone": None,
        "html_url": f"https://github.com/{REPO}/issues/{number}",
        "created_at": STAMP.format(day=1),
        "updated_at": STAMP.format(day=day),
        "closed_at": None,
    } | fields


class FakeRepo:
    """``acme/app`` on GitHub, read with a pasted token kept in ``store``;
    the settings name ``named``. ``refuse`` answers every call with a status,
    or only those past the first ``refuse_after``."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, named: str = "") -> None:
        self.store = use_store(monkeypatch)
        self.store.values["TRACKER_GITHUB_TOKEN"] = "pasted"
        monkeypatch.setattr(settings, "TRACKER_GITHUB_TOKEN", None)
        monkeypatch.setattr(settings, "TRACKER_GITHUB_REPOS", named)
        self.milestones: list[dict[str, Any]] = []
        self.issues: list[dict[str, Any]] = []
        self.per_page = 100
        self.refuse: int | None = None
        self.refuse_after = 0
        self.asked = answering(monkeypatch, self._answer)

    @property
    def tokens(self) -> list[str]:
        """The token each call was made with."""
        return [r.headers["authorization"].split()[1] for r in self.asked]

    def asked_for(self, what: str) -> list[httpx.Request]:
        return [r for r in self.asked if r.url.path.endswith(f"/{what}")]

    def _answer(self, request: httpx.Request) -> httpx.Response:
        if self.refuse is not None and len(self.asked) > self.refuse_after:
            return httpx.Response(self.refuse, json={"message": "no"})
        params = request.url.params
        if request.url.path == f"/repos/{REPO}/milestones":
            rows = self.milestones
        elif request.url.path == f"/repos/{REPO}/issues":
            since = params.get("since", "")
            assert (params["sort"], params["direction"]) == ("updated", "asc")
            rows = sorted(
                (i for i in self.issues if i["updated_at"] >= since),
                key=lambda i: i["updated_at"],
            )
        else:
            return httpx.Response(404, json={"message": "Not Found"})
        page = int(params.get("page", 1))
        start = (page - 1) * self.per_page
        found = rows[start : start + self.per_page]
        etag = hashlib.sha256(repr((str(request.url), found)).encode()).hexdigest()
        if request.headers.get("if-none-match") == etag:
            return httpx.Response(304)
        headers = {"etag": etag}
        if start + self.per_page < len(rows):
            following = request.url.copy_set_param("page", page + 1)
            headers["link"] = f'<{following}>; rel="next"'
        return httpx.Response(200, json=found, headers=headers)
