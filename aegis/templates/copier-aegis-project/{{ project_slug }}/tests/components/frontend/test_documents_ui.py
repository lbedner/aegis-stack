"""The Documents card and modal, minus the runtime.

Only the pure edges: what a row shows for its date, what the search box
matches, and that the card renders the counts the health check hands it.
What a job's row says is the service's (``test_documents_activity``).
"""

from typing import Any

import flet as ft
import pytest

from app.components.frontend.controls.buttons import PulseButton
from app.components.frontend.controls.snack_bar import ErrorSnackBar, SuccessSnackBar
from app.components.frontend.dashboard.cards.documents_card import DocumentsCard
from app.components.frontend.dashboard.modals.documents_actions import start_extraction
from app.components.frontend.dashboard.modals.documents_activity import ActivityTab
from app.components.frontend.dashboard.modals.documents_detail_pane import (
    DocumentDetailPane,
    _chosen,
    replaces_options,
)
from app.components.frontend.dashboard.modals.documents_modal import (
    display_date,
    matching_documents,
)
from app.components.frontend.theme import AegisTheme as Theme
from app.services.documents.domains.extraction.activity import ActivityRow
from app.services.documents.health import DOCUMENTS_MODAL_ID
from app.services.system.models import ComponentStatus, ComponentStatusType
from tests.components.frontend._fakes import FakePage
from tests.components.frontend._tree import found, texts


@pytest.mark.parametrize(
    ("dated", "shown"),
    [("2026-08-27", "Aug 27, 2026"), (None, "Aug 31, 2026")],
    ids=["its own date", "when it arrived"],
)
def test_a_document_shows_its_own_date_or_when_it_arrived(
    dated: str | None, shown: str
) -> None:
    doc = {"document_date": dated, "received_at": "2026-08-31T14:02:11"}
    assert display_date(doc) == shown


def test_search_matches_title_and_tags_not_storage_keys() -> None:
    docs = [
        {"title": "Renewal request", "tags": ["medicaid"], "storage_key": "sha256/ab"},
        {"title": "HVCU statement", "tags": [], "storage_key": "sha256/medicaid"},
    ]

    assert matching_documents(docs, "medic") == docs[:1]
    assert matching_documents(docs, "hvcu") == docs[1:]
    assert matching_documents(docs, "") == docs


def test_card_shows_the_counts_the_health_check_reports() -> None:
    status = ComponentStatus(
        name="documents",
        status=ComponentStatusType.HEALTHY,
        message="47 documents",
        metadata={"total": 47, "this_month": 6, "bytes": 222_298_112},
    )

    card = DocumentsCard(status).build()

    # The card opens the modal registered under the same id: one constant.
    assert card.component_name == DOCUMENTS_MODAL_ID
    assert {"47", "6", "212.0 MB"} <= set(texts(card))


def test_replaces_options_offer_every_other_document_and_nothing() -> None:
    docs = [
        {"id": 1, "title": "POA draft"},
        {"id": 2, "title": "POA executed"},
        {"id": 3, "title": "Statement"},
    ]

    assert replaces_options(docs, current_id=2) == [
        ("none", "Nothing"),
        ("1", "POA draft"),
        ("3", "Statement"),
    ]


@pytest.mark.parametrize(
    ("picked", "saved"), [("none", None), ("", None), (None, None), ("mail", "mail")]
)
def test_placeholders_save_as_no_value(picked: str | None, saved: str | None) -> None:
    assert _chosen(picked) == saved


@pytest.mark.parametrize(
    ("state", "says", "moving", "color"),
    [
        ({"running": True}, "Reading page 2 of 5", True, None),
        (
            {"running": True, "queued": True},
            "Queued",
            False,
            ft.Colors.ON_SURFACE_VARIANT,
        ),
        (
            {"running": True, "queued": True, "stalled": True},
            "Waiting",
            False,
            Theme.Colors.WARNING,
        ),
        ({"failed": True}, "Failed", False, Theme.Colors.ERROR),
        # Seven pages a model refused is not a green tick.
        ({"incomplete": True}, "Reading page 2 of 5", False, Theme.Colors.WARNING),
        ({}, "Reading page 2 of 5", False, Theme.Colors.PRIMARY),
    ],
    ids=["reading", "queued", "stalled", "failed", "incomplete", "done"],
)
def test_a_status_cell_moves_only_for_a_job_a_worker_took(
    state: dict[str, bool], says: str, moving: bool, color: str | None
) -> None:
    """A sweeping bar is the claim that work is under way."""
    flags = dict.fromkeys(
        ("running", "failed", "queued", "stalled", "incomplete"), False
    )
    row = ActivityRow(
        job_id="a",
        document_id=1,
        title="Doc",
        detail="Reading page 2 of 5",
        when="just now",
        started_at="",
        **{**flags, **state},
    )

    cell = ActivityTab._status_cell(row)

    bars = found(cell, ft.ProgressBar)
    assert bool(bars) is moving
    assert says in texts(cell)
    assert getattr(cell, "color", None) == color


READ = {"page_number": 1, "status": "read"}
UNREAD = {"page_number": 2, "status": "unread"}


@pytest.mark.parametrize(
    ("pages", "force"),
    [([], False), ([UNREAD], False), ([READ, UNREAD], False), ([READ], True)],
    ids=["never extracted", "unread", "one left", "all read"],
)
async def test_extract_asks_for_the_run_that_is_worth_making(
    pages: list[dict[str, Any]], force: bool
) -> None:
    """Plain Extract on a fully read document does nothing, so the button
    turns into a force: every page again, with the model now in use."""
    asked: list[str] = []

    class Api:
        async def post(self, path: str) -> dict[str, str]:
            asked.append(path)
            return {"job_id": "j"}

    page = FakePage()
    pane = DocumentDetailPane.__new__(DocumentDetailPane)
    pane.page = page
    pane._doc = {"id": 7, "title": "Doc"}
    pane._api = Api
    pane._extract_button = PulseButton(on_click_callable=lambda: None, text="Extract")

    pane._sync_extract_state(pages)
    await pane._extract()

    button = pane._extract_button
    assert button.text == button.content.value
    assert button.text == ("Force extract" if force else "Extract")
    assert bool(button.tooltip) is force
    query = "background=true&force=true" if force else "background=true"
    assert asked == [f"/api/v1/documents/7/extract?{query}"]
    assert [type(shown) for shown in page.opened] == [SuccessSnackBar]


async def test_a_run_that_did_not_start_says_so() -> None:
    class Api:
        async def post(self, path: str) -> None:
            return None

    page = FakePage()
    await start_extraction(page, Api(), {"id": 7}, force=False)

    assert [type(shown) for shown in page.opened] == [ErrorSnackBar]
