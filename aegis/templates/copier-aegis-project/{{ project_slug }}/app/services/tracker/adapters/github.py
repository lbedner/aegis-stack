"""GitHub Issues: a repo's milestones and issues, its pull requests among
them, read and, one approved change at a time, written.

Issues are read oldest change first and the cursor is the last change read,
so a read cut short is carried on by the next one. It is GitHub's time, never
this app's clock.
"""

from collections.abc import AsyncGenerator
from datetime import datetime
import re
from typing import Any

import httpx
from pydantic import BaseModel

from app.core import secrets
from app.core.config import settings
from app.core.github import GitHub, RateLimitedError, connected_token, verify_token
from app.core.log import logger
from app.core.secrets import Secret
from app.core.time import as_stored
from app.services.tracker.adapters.base import (
    Fetched,
    FetchError,
    Provider,
    SendError,
    Sent,
    SourceNameError,
)
from app.services.tracker.models import (
    Change,
    CloseItem,
    ItemFields,
    MilestoneEdit,
    MilestoneFields,
    MoveItem,
    NewComment,
    NewItem,
    NewMilestone,
    TrackerSource,
)

TOKEN = "TRACKER_GITHUB_TOKEN"
SECRETS = (Secret(TOKEN, owner="Tracker", label="GitHub token", verify=verify_token),)
# ``owner/repo``, as GitHub allows them; a name of only dots is a path.
REPO = re.compile(r"[a-z0-9][a-z0-9-]*/(?!\.+$)[a-z0-9._-]+")
PER_PAGE = 100
# The most pages of one list a sync reads; the next carries on.
MOST_PAGES = 50
# A change is made while someone waits on its card.
SEND_SECONDS = 15.0
# It never reached GitHub; any other lost connection may have.
NEVER_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)


class Cursor(BaseModel):
    """How far a repo has been read. An ``ETag`` is kept only for a list
    that fits one page: a 304 speaks for that page, not those after it."""

    milestones_etag: str | None = None
    items_etag: str | None = None
    since: str | None = None


def locate(name: str) -> str:
    """GitHub's names ignore case, so a repo is kept in lower case."""
    repo = name.strip().lower()
    if not REPO.fullmatch(repo):
        raise SourceNameError(f"{name!r} is not a GitHub repo: write it owner/repo")
    return repo


def configured() -> list[str]:
    """The repos ``TRACKER_GITHUB_REPOS`` names; one that is no repo is
    logged and passed over, so a typo stops only itself."""
    found: dict[str, None] = {}
    for name in filter(str.strip, settings.TRACKER_GITHUB_REPOS.split(",")):
        try:
            found[locate(name)] = None
        except SourceNameError as exc:
            logger.warning("TRACKER_GITHUB_REPOS: skipped", reason=str(exc))
    return list(found)


async def _token(source: TrackerSource, refused: type[Exception]) -> str:
    """Its owner's connected account, else the pasted token; without either,
    ``refused`` says what to set."""
    token = await connected_token(source.owner_user_id) or await secrets.get(TOKEN)
    if not token:
        raise refused(f"No GitHub token: connect GitHub, or set {TOKEN}")
    return token


async def fetch(source: TrackerSource) -> AsyncGenerator[Fetched]:
    """What changed in the repo: its milestones, then its issues by the
    page."""
    token = await _token(source, FetchError)
    cursor = Cursor.model_validate(source.cursor)
    try:
        async with GitHub(token) as api:
            yield await _milestones(api, source.location, cursor)
            async for page in _items(api, source.location, cursor):
                yield page
    except httpx.HTTPError as exc:
        raise FetchError(_why(exc, source.location)) from exc


async def send(source: TrackerSource, change: Change) -> Sent:
    """Make ``change`` in the repo, with the token it is read with."""
    method, path, body = _request(change)
    token = await _token(source, SendError)
    try:
        async with GitHub(token, timeout=SEND_SECONDS, patience=0) as api:
            answer = await api.request(
                method, f"/repos/{source.location}{path}", json=body
            )
            answer.raise_for_status()
    except httpx.HTTPError as exc:
        raise SendError(_why_not(exc, source.location)) from exc
    try:
        return _made(change, answer.json(), source.location)
    except (ValueError, KeyError, TypeError):
        # Made all the same: failing the card would have it made again.
        logger.exception("GitHub's answer to a change made no sense")
        return Sent(url=None)


def _made(change: Change, row: dict[str, Any], repo: str) -> Sent:
    """What ``change`` left, as GitHub answered it."""
    match change:
        case NewItem() | MoveItem() | CloseItem():
            return Sent(row["html_url"], items=[_item(row, repo)])
        case NewMilestone() | MilestoneEdit():
            return Sent(row["html_url"], milestones=[_milestone(row)])
    return Sent(row["html_url"])


def _number(key: str) -> int:
    """An issue's or a milestone's number: it goes into an address."""
    if not (key.isascii() and key.isdigit()):
        raise SendError(f"{key!r} is not a number GitHub gave out")
    return int(key)


def _request(change: Change) -> tuple[str, str, dict[str, Any]]:
    """The call ``change`` is on GitHub, its path under the repo's."""
    match change:
        case NewItem():
            body = change.model_dump(include={"title", "body"}, exclude_none=True)
            if change.milestone is not None:
                body["milestone"] = _number(change.milestone)
            return "POST", "/issues", body
        case MoveItem():
            to = None if change.milestone is None else _number(change.milestone)
            return "PATCH", f"/issues/{_number(change.item)}", {"milestone": to}
        case CloseItem():
            body = {"state": "closed", "state_reason": "completed"}
            return "PATCH", f"/issues/{_number(change.item)}", body
        case NewMilestone():
            return "POST", "/milestones", _written(change)
        case MilestoneEdit():
            path = f"/milestones/{_number(change.milestone)}"
            return "PATCH", path, _written(change)
        case NewComment():
            path = f"/issues/{_number(change.item)}/comments"
            return "POST", path, {"body": change.body}
    raise SendError(f"GitHub has no way to make a {type(change).__name__}")


def _written(change: NewMilestone | MilestoneEdit) -> dict[str, Any]:
    """A milestone as GitHub is told it: only what ``change`` says of it."""
    body = change.model_dump(include={"title", "description"}, exclude_none=True)
    if change.due_on is not None:
        # Midday: GitHub keeps the day it is on its own coast.
        due = change.due_on and f"{change.due_on.isoformat()}T12:00:00Z"
        body["due_on"] = due or None
    return body


def _why_not(exc: httpx.HTTPError, repo: str) -> str:
    """Why a change was not made, or may have been."""
    if isinstance(exc, httpx.HTTPStatusError):
        unsure = exc.response.is_server_error
    else:
        unsure = not isinstance(exc, NEVER_SENT)
    if unsure:
        return (
            "GitHub did not say whether it was made: look there before "
            "approving it again"
        )
    if isinstance(exc, httpx.HTTPStatusError) and not isinstance(exc, RateLimitedError):
        status = exc.response.status_code
        if status == httpx.codes.FORBIDDEN:
            return f"GitHub will not let this token change {repo}: it needs write on Issues"
        if status == httpx.codes.NOT_FOUND:
            return (
                f"GitHub has no such thing at {repo}, or this token cannot write there"
            )
        if status == httpx.codes.UNPROCESSABLE_ENTITY:
            return f"GitHub refused it: {exc.response.json().get('message')}"
    return _why(exc, repo)


def _why(exc: httpx.HTTPError, repo: str) -> str:
    if isinstance(exc, httpx.HTTPStatusError) and not isinstance(exc, RateLimitedError):
        status = exc.response.status_code
        if status == httpx.codes.UNAUTHORIZED:
            return f"GitHub refused the token: connect GitHub again, or replace {TOKEN}"
        if status in (httpx.codes.FORBIDDEN, httpx.codes.NOT_FOUND):
            return f"GitHub shows this token no issues at {repo}"
    # A connection that never opened may say nothing.
    return str(exc) or type(exc).__name__


async def _pages(
    api: GitHub, path: str, params: dict[str, Any], etag: str | None
) -> AsyncGenerator[httpx.Response]:
    """A list's pages, ``MOST_PAGES`` at most; none where it is unchanged."""
    read = 0
    async for page in api.pages(path, {"per_page": PER_PAGE} | params, etag):
        if page.status_code == httpx.codes.NOT_MODIFIED:
            return
        yield page
        read += 1
        if read == MOST_PAGES:
            return


def _etag(page: httpx.Response) -> str | None:
    """A list's ``ETag``, where its first ``page`` is all of it."""
    return None if "next" in page.links else page.headers.get("etag")


async def _milestones(api: GitHub, repo: str, cursor: Cursor) -> Fetched:
    path = f"/repos/{repo}/milestones"
    asked = _pages(api, path, {"state": "all"}, cursor.milestones_etag)
    pages = [page async for page in asked]
    if not pages:
        return Fetched(cursor.model_dump())
    cursor.milestones_etag = _etag(pages[0])
    return Fetched(
        cursor.model_dump(),
        milestones=[_milestone(row) for page in pages for row in page.json()],
        every_milestone="next" not in pages[-1].links,
    )


async def _items(api: GitHub, repo: str, cursor: Cursor) -> AsyncGenerator[Fetched]:
    params = {"state": "all", "sort": "updated", "direction": "asc"}
    asked = cursor.since
    if asked:
        params["since"] = asked
    async for page in _pages(api, f"/repos/{repo}/issues", params, cursor.items_etag):
        rows = page.json()
        cursor.since = rows[-1]["updated_at"] if rows else cursor.since
        # An ``ETag`` answers for the address it came from, ``since`` included.
        cursor.items_etag = _etag(page) if cursor.since == asked else None
        yield Fetched(cursor.model_dump(), items=[_item(row, repo) for row in rows])


def _time(value: str | None) -> datetime | None:
    return as_stored(datetime.fromisoformat(value)) if value else None


def _milestone(row: dict[str, Any]) -> MilestoneFields:
    # A due date is that day's midnight on GitHub's own coast, so its UTC
    # date is the day picked.
    due = _time(row["due_on"])
    return MilestoneFields(
        key=str(row["number"]),
        title=row["title"],
        description=row["description"],
        state=row["state"],
        due_on=due.date() if due else None,
        open_items=row["open_issues"],
        closed_items=row["closed_issues"],
        url=row["html_url"],
        opened_at=_time(row["created_at"]),
        updated_at=_time(row["updated_at"]),
        closed_at=_time(row["closed_at"]),
    )


def _item(row: dict[str, Any], repo: str) -> ItemFields:
    extra: dict[str, Any] = {}
    if row.get("state_reason"):
        extra["state_reason"] = row["state_reason"]
    if pull := row.get("pull_request"):
        extra |= {
            "draft": bool(row.get("draft")),
            "merged_at": pull.get("merged_at"),
        }
    return ItemFields(
        key=str(row["number"]),
        title=row["title"],
        body=row["body"],
        state=row["state"],
        # A deleted account leaves its issues without one.
        author=(row["user"] or {}).get("login"),
        labels=[label["name"] for label in row["labels"]],
        assignees=[person["login"] for person in row["assignees"]],
        milestone_key=str(row["milestone"]["number"]) if row["milestone"] else None,
        parent_key=_parent(row.get("parent_issue_url"), repo),
        url=row["html_url"],
        opened_at=_time(row["created_at"]),
        updated_at=_time(row["updated_at"]),
        closed_at=_time(row["closed_at"]),
        pull_request="pull_request" in row,
        extra=extra,
    )


def _parent(url: str | None, repo: str) -> str | None:
    """The issue this one is under, where it is in the same repo."""
    there, _, number = (url or "").rpartition("/issues/")
    return number if there.lower().endswith(f"/repos/{repo}") else None


PROVIDER = Provider(
    "github",
    setting="TRACKER_GITHUB_REPOS",
    locate=locate,
    configured=configured,
    connected=connected_token,
    fetch=fetch,
    send=send,
)
