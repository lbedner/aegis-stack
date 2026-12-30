"""The Overseer Tracker page: the sources with their last sync and its error,
added, synced and removed; the milestones and how far along each is; and the
items, a milestone's own among them. Everything goes through
``TrackerService`` on the request's session.
"""

from datetime import timedelta
from typing import Any

from fastapi.testclient import TestClient
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession
from starlette.datastructures import QueryParams

pytest.importorskip("app.services.tracker", reason="no tracker in this stack")

from app.components.web_frontend import overseer_tracker  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.time import today  # noqa: E402
from app.services.system.models import ComponentStatus  # noqa: E402
from app.services.tracker.service import TrackerService  # noqa: E402
from tests._session import in_turn, opens  # noqa: E402
from tests._tracker import (  # noqa: E402
    REPO,
    FakeRepo,
    being_read,
    issue,
    milestone,
    run_by_admins,
)
from tests.web.dom import (  # noqa: E402
    asked,
    button,
    facts,
    figures,
    none,
    one,
    select,
    table_rows,
    table_text,
    text,
    triggers,
)
from tests.web.overseer import (  # noqa: E402
    frame_html,
    overseer_with,
    page_html,
    sent_events,
)

PAGE = "/overseer/services/tracker"
SOURCES = "/partials/overseer/tracker/sources"

overseer = overseer_with(
    services=[ComponentStatus(name="tracker", message="Tracker ready")]
)


@pytest.fixture
def repo(monkeypatch: pytest.MonkeyPatch) -> FakeRepo:
    """``acme/app`` with a milestone under way, one done, and its work."""
    run_by_admins(monkeypatch)
    fake = FakeRepo(monkeypatch)
    late = (today() - timedelta(days=3)).isoformat()
    fake.milestones = [
        milestone(6, "Beta", state="closed", open_issues=0, closed_issues=4),
        milestone(
            7, "Launch", open_issues=1, closed_issues=3, due_on=f"{late}T08:00:00Z"
        ),
    ]
    fake.issues = [
        issue(1, "Login is broken", day=2, milestone={"number": 7}),
        issue(2, "Dark mode", day=3, state="closed", labels=[{"name": "ui"}]),
        issue(3, "Fix login", day=4, pull_request={"merged_at": None}),
    ]
    return fake


def _get(client: TestClient, section: str = "", query: str = "") -> str:
    return page_html(client, PAGE, section, query)


def _add(client: TestClient) -> str:
    """The page's sources once ``acme/app`` is among them."""
    added = client.post(SOURCES, data={"location": REPO})
    assert added.status_code == 200, added.text
    return added.text


def _verb(html: str, label: str) -> Any:
    """The one source's ``label`` in its options menu."""
    (row,) = table_rows(html, "#tracker-sources table")
    return button(row["Actions"], label)


@pytest.fixture
def synced(overseer: TestClient, repo: FakeRepo) -> TestClient:
    sync = _verb(_add(overseer), "Sync now").get("hx-post")
    assert overseer.post(sync).status_code == 200
    return overseer


def _titles(html: str) -> list[str]:
    rows = table_rows(html, "#tracker-items table")
    return [text(one(row["Title"], "a")) for row in rows]


def _drawer_url(html: str) -> str:
    return one(html, "[data-drawer-sync]").get("data-drawer-url")


def test_a_source_is_added_and_synced(overseer: TestClient, repo: FakeRepo) -> None:
    html = _add(overseer)
    (before,) = table_text(html, "#tracker-sources table")
    assert (before["Source"], before["Status"]) == (REPO, "Not synced yet")

    sync = _verb(html, "Sync now")
    # A selector htmx cannot read stops the click from sending anything.
    one(html, sync.get("hx-indicator"))
    said = overseer.post(sync.get("hx-post"))
    (after,) = table_text(said.text, "#tracker-sources table")
    assert (after["Status"], after["Last sync"]) == ("Up to date", "just now")
    assert triggers(said)["toast"]["tone"] == "ok"
    # The figures are drawn again with it.
    shown = figures(said.text, "#tracker-figures")
    assert (shown["Open items"], shown["Closed items"]) == ("1", "1")


def test_what_is_no_repo_is_refused_in_words(
    overseer: TestClient, repo: FakeRepo
) -> None:
    refused = overseer.post(SOURCES, data={"location": "nonsense"})
    assert refused.status_code == 422
    assert "owner/repo" in refused.json()["detail"]
    none(_get(overseer), "#tracker-sources table")


def test_a_failed_sync_is_said_and_stays_on_its_source(
    overseer: TestClient, repo: FakeRepo
) -> None:
    sync = _verb(_add(overseer), "Sync now").get("hx-post")
    repo.refuse = 401
    toast = triggers(overseer.post(sync))["toast"]
    assert toast["tone"] == "error" and "refused the token" in toast["text"]
    (row,) = table_text(_get(overseer), "#tracker-sources table")
    assert row["Status"].startswith("Failed") and "refused the token" in row["Status"]


def test_a_source_is_removed_once_confirmed(synced: TestClient) -> None:
    title, confirm = asked(synced, _verb(_get(synced), "Remove"))
    assert REPO in title
    assert synced.delete(confirm.get("hx-delete")).status_code == 204
    none(_get(synced), "#tracker-sources table")
    # Gone since, from another tab: said, and no longer drawn.
    assert synced.delete(confirm.get("hx-delete")).status_code == 404
    late = synced.post(confirm.get("hx-delete") + "/sync")
    assert triggers(late)["toast"]["tone"] == "error"


def test_a_source_the_settings_name_says_where_to_remove_it(
    synced: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, confirm = asked(synced, _verb(_get(synced), "Remove"))
    monkeypatch.setattr(settings, "TRACKER_GITHUB_REPOS", REPO)
    refused = synced.delete(confirm.get("hx-delete"))
    assert refused.status_code == 409
    assert "TRACKER_GITHUB_REPOS" in refused.json()["detail"]


def test_milestones_show_how_far_along_they_are(synced: TestClient) -> None:
    launch, beta = table_text(_get(synced, "milestones"), "#tracker-milestones table")
    # GitHub's counts, not the rows kept; what is open comes first.
    assert (launch["Milestone"], launch["Progress"]) == ("Launch", "3 of 4")
    assert "overdue" in launch["Due"]
    assert (beta["Milestone"], beta["Progress"], beta["Due"]) == ("Beta", "4 of 4", "-")


def test_milestones_are_filtered_in_the_browser(synced: TestClient) -> None:
    html = _get(synced, "milestones", "state=closed")
    rows = select(html, "#tracker-milestones tbody tr")
    assert [row.get("data-facet-state") for row in rows] == ["open", "closed"]
    (ticked,) = select(html, "form[data-facets] input[name=state][checked]")
    assert ticked.get("value") == "closed"


def test_a_milestone_opens_to_its_own_items(synced: TestClient) -> None:
    (launch, _) = select(_get(synced, "milestones"), "#tracker-milestones tbody a")
    html = synced.get(launch.get("href")).text
    assert _titles(html) == ["Login is broken"]
    assert "Launch" in text(one(html, "#tracker-milestone"))
    # Its number means nothing without its source.
    assert len(_titles(_get(synced, "items", "milestone=7"))) == 2


@pytest.mark.parametrize(
    ("query", "found"),
    [
        ("", ["Dark mode", "Login is broken"]),
        ("state=open", ["Login is broken"]),
        ("q=DARK", ["Dark mode"]),
        ("pull_requests=1", ["Fix login", "Dark mode", "Login is broken"]),
        ("state=nonsense&source=999&page=nonsense", ["Dark mode", "Login is broken"]),
    ],
)
def test_items_are_narrowed_on_the_server(
    synced: TestClient, query: str, found: list[str]
) -> None:
    assert _titles(_get(synced, "items", query)) == found


def test_items_are_paged_with_their_filters(
    synced: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(overseer_tracker, "PAGE_SIZE", 1)
    first = _get(synced, "items", "q=o")
    assert _titles(first) == ["Dark mode"]
    none(first, "a[rel=prev]")
    second = synced.get(one(first, "a[rel=next]").get("href")).text
    assert _titles(second) == ["Login is broken"]
    none(second, "a[rel=next]")
    # Past what a database counts to is a page with nothing on it.
    none(_get(synced, "items", f"page={10**20}"), "#tracker-items tbody a")


def test_an_item_opens_as_the_text_a_stranger_wrote(
    overseer: TestClient, repo: FakeRepo
) -> None:
    repo.issues = [
        issue(9, "<b>Loud</b>", body="<script>alert(1)</script> ![](http://x/p.png)")
    ]
    overseer.post(_verb(_add(overseer), "Sync now").get("hx-post"))
    html = _get(overseer, "items")
    assert _titles(html) == ["<b>Loud</b>"]
    # The open item is in the address, so a link to it opens it again.
    opened = overseer.get(one(html, "#tracker-items tbody a").get("href")).text
    assert _titles(opened) == ["<b>Loud</b>"]
    drawer = overseer.get(_drawer_url(opened)).text
    none(drawer, "script, img, b")
    assert "<script>alert(1)</script>" in text(one(drawer, "#tracker-item-body"))
    assert facts(drawer, "#tracker-item")["Author"] == "ada"
    assert one(drawer, "a[target=_blank]").get("href").endswith("/issues/9")


@pytest.mark.parametrize("gone", ["1/999", "999/1", f"{10**20}/1"])
def test_an_item_that_is_gone_is_not_found(synced: TestClient, gone: str) -> None:
    drawer = f"/partials/overseer/tracker/items/{gone}/drawer"
    assert synced.get(drawer).status_code == 404


@pytest.mark.parametrize("wanted", ["", "nonsense", "999-1", "1-"])
def test_an_address_that_names_no_item_opens_none(
    synced: TestClient, wanted: str
) -> None:
    assert not _drawer_url(_get(synced, "items", f"item={wanted}"))


def _opener(html: str, label: str) -> str:
    return button(html, label).get("hx-get")


def _sent(client: TestClient, form: str, **typed: str) -> Any:
    """``form`` sent as a browser would: what it holds, then ``typed``."""
    (sheet,) = select(client.get(form).text, "form")
    held = {
        f.get("name"): f.text or "" if f.tag == "textarea" else f.get("value") or ""
        for f in sheet.cssselect("input[name], textarea[name]")
    }
    held |= {
        s.get("name"): s.cssselect("option[selected]")[0].get("value")
        for s in sheet.cssselect("select")
    }
    # A browser ends a textarea's lines its own way.
    held = {k: v.replace("\n", "\r\n") for k, v in held.items()}
    return client.post(sheet.get("hx-post"), data=held | typed)


def _approve(client: TestClient, card: str) -> str:
    return client.post(button(card, "Approve").get("hx-post")).text


def test_a_new_item_is_made_once_its_card_is_approved(
    synced: TestClient, repo: FakeRepo
) -> None:
    form = _opener(_get(synced, "items", "source=1&milestone=7"), "New item")
    body = "As CSV → PDF\n\n- one\n  - two"
    card = _sent(synced, form, title="Export invoices", body=body).text
    assert facts(card, "[data-change]") == {
        "In": REPO,
        "Milestone": "#7 Launch",
        "Text": "As CSV → PDF - one - two",
    }
    # Read as it was typed: the lines are what is approved.
    said = [w.text_content() for w in select(card, "[data-will]")]
    assert body in said
    assert repo.made == []
    done = _approve(synced, card)
    assert "Approved" in done
    assert "acme/app/issues/" in one(done, "[data-note] a").get("href")
    assert [path for _, path, _ in repo.made] == ["/issues"]
    assert "Export invoices" in _titles(_get(synced, "items"))


def test_an_item_is_commented_on_and_moved_from_its_drawer(
    synced: TestClient, repo: FakeRepo
) -> None:
    drawer = synced.get("/partials/overseer/tracker/items/1/1/drawer").text
    _approve(synced, _sent(synced, _opener(drawer, "Comment"), body="Seen").text)
    _approve(synced, _sent(synced, _opener(drawer, "Move"), milestone="").text)
    assert [(path, body) for _, path, body in repo.made] == [
        ("/issues/1/comments", {"body": "Seen"}),
        ("/issues/1", {"milestone": None}),
    ]


def test_an_open_item_is_closed_from_its_drawer(
    synced: TestClient, repo: FakeRepo
) -> None:
    """There is nothing to fill in: the button goes straight to the card."""
    drawer = "/partials/overseer/tracker/items/1/1/drawer"
    close = button(synced.get(drawer).text, "Close").get("hx-post")
    _approve(synced, synced.post(close).text)
    assert [(path, body) for _, path, body in repo.made] == [
        ("/issues/1", {"state": "closed", "state_reason": "completed"})
    ]


def test_a_closed_item_has_nothing_to_close(
    overseer: TestClient, repo: FakeRepo
) -> None:
    repo.issues[0]["state"] = "closed"
    overseer.post(_verb(_add(overseer), "Sync now").get("hx-post"))
    drawer = overseer.get("/partials/overseer/tracker/items/1/1/drawer").text
    assert "Close" not in [text(b) for b in select(drawer, "button")]


def test_a_new_milestone_is_made_from_the_milestones_page(
    synced: TestClient, repo: FakeRepo
) -> None:
    form = _opener(_get(synced, "milestones"), "New milestone")
    _approve(synced, _sent(synced, form, title="Search").text)
    assert repo.made == [("POST", "/milestones", {"title": "Search"})]
    assert "Search" in text(one(_get(synced, "milestones"), "#tracker-milestones"))


def test_a_milestones_edit_sends_only_what_was_changed(
    overseer: TestClient, repo: FakeRepo
) -> None:
    repo.milestones[1]["description"] = "One\nTwo"
    overseer.post(_verb(_add(overseer), "Sync now").get("hx-post"))
    form = _opener(_get(overseer, "items", "source=1&milestone=7"), "Edit")
    untouched = _sent(overseer, form)
    assert untouched.status_code == 422
    assert "Change its title, description or due date" in untouched.text
    _approve(overseer, _sent(overseer, form, title="Launch day", due_on="").text)
    edits = {"title": "Launch day", "due_on": None}
    assert repo.made == [("PATCH", "/milestones/7", edits)]


def test_what_waits_is_listed_on_the_overview(
    synced: TestClient, repo: FakeRepo
) -> None:
    drawer = synced.get("/partials/overseer/tracker/items/1/1/drawer").text
    _sent(synced, _opener(drawer, "Comment"), body="Later")
    html = _get(synced)
    waiting = one(html, "#tracker-waiting [hx-get]").get("hx-get")
    cards = synced.get(waiting).text
    assert facts(cards, "[data-change]")["Comment"] == "Later"
    # Deciding one draws the Overview again.
    assert one(html, "#tracker-overview [data-redraws]").get("hx-get") == PAGE
    # Another service's page does not show the tracker's.
    other = synced.get(waiting.replace("tracker", "finance")).text
    none(other, "[data-change]")


def test_with_several_sources_a_new_item_asks_for_one(synced: TestClient) -> None:
    synced.post(SOURCES, data={"location": "acme/other"})
    everywhere = select(_get(synced, "items"), "button")
    assert "New item" not in [text(b) for b in everywhere]
    assert _opener(_get(synced, "items", "source=1"), "New item")


@pytest.mark.parametrize(
    "form",
    [
        "9/tracker.create_item",
        "1/tracker.nonsense",
        "1/tracker.comment?item=999",
        "1/tracker.move_item?item=x",
        "1/tracker.update_milestone?milestone=999",
    ],
)
def test_there_is_no_form_for_what_is_not_there(synced: TestClient, form: str) -> None:
    assert synced.get(f"/partials/overseer/tracker/changes/{form}").status_code == 404


@pytest.mark.parametrize(
    ("section", "query", "event", "now"),
    [
        ("overview", "", "tracker-figures", "Open items 41"),
        ("milestones", "", "tracker-milestones", "Launch it"),
        ("items", "state=open&q=broken", "tracker-items", "Still broken"),
    ],
)
@in_turn
async def test_an_open_page_shows_a_sync_as_it_lands(
    synced: TestClient,
    repo: FakeRepo,
    async_db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    section: str,
    query: str,
    event: str,
    now: str,
) -> None:
    """What changed on GitHub is on the page once its source is read again,
    in the list as it is filtered."""

    def said(sent: str) -> str:
        return text(select(frame_html(sent), "*")[0])

    page = _get(synced, section.replace("overview", ""), query)
    address = one(page, "#overseer-main [sse-connect]")
    path, _, asked_for = address.get("sse-connect").partition("?")
    assert path.endswith(f"/{section}/events")
    monkeypatch.setattr(overseer_tracker, "get_async_session", opens(async_db_session))
    monkeypatch.setattr(overseer_tracker, "LIVE_SECONDS", 0.0)
    parts = len(overseer_tracker.LIVE[section])
    stream = overseer_tracker.events(section, QueryParams(asked_for), parts + 1)
    before = [await anext(stream) for _ in range(parts)]
    assert not any(now in said(sent) for sent in before)

    repo.milestones[1] |= {"title": "Launch it"}
    repo.issues += [issue(n, "Still broken", day=5) for n in range(10, 50)]
    repo.issues.append(issue(50, "Closed", day=6, state="closed"))
    service = TrackerService(async_db_session)
    (source,) = await service.sources()
    await service.sync(source.id or 0)

    (sent,) = await sent_events(stream)
    assert f"event: {event}" in sent and now in said(sent)
    assert section != "items" or "Closed" not in said(sent)


async def test_a_source_being_read_is_not_read_twice(
    overseer: TestClient, repo: FakeRepo, async_db_session: AsyncSession
) -> None:
    sync = _verb(_add(overseer), "Sync now").get("hx-post")
    await being_read(async_db_session)

    toast = triggers(overseer.post(sync))["toast"]
    assert toast["tone"] == "ok" and "being read now" in toast["text"]
