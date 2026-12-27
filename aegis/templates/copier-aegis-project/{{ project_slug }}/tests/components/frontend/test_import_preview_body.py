"""The import dialogs' bodies: the review, and the completion summary.

The review is the last thing between a file and several thousand rows of
someone's money, so the property pinned here is COVERAGE: every count the
preview carries has to reach the screen. A count the builder silently
drops does not look broken, it looks like "that will not happen" - which
is the one way this dialog can lie.

The second property is that the counts which change the ledger look
different from the counts which do not. Add / update / already-have are
cards; scheduled and errors are dots. Reading a skipped row as an
incoming one is the same mistake in the other direction.

The third is that the two dialogs agree. They show the SAME five numbers,
before and after, and a reader compares them - so they are built from one
shared layout rather than two that drift.
"""

from collections.abc import Callable
from typing import Any

import flet as ft
import pytest

from app.components.frontend.controls import (
    PrimaryText,
    SecondaryText,
    StatusDot,
    Tag,
)
from app.components.frontend.dashboard.modals.finance_modal import (
    import_preview_body,
    import_summary_body,
    import_up_to_date_body,
    investment_import_preview_body,
    investment_target_options,
)
from app.components.frontend.dashboard.modals.finance_modal.import_summary import (
    nothing_to_import,
)
from app.components.frontend.dashboard.modals.modal_sections import (
    MetricCard,
    RankedBarCard,
)
from app.components.frontend.theme import AegisTheme as Theme
from tests.components.frontend._tree import texts as _texts
from tests.components.frontend._tree import walk as _walk


def _of_type(node: ft.Control, kind: type) -> list[Any]:
    return [c for c in _walk(node) if isinstance(c, kind)]


def _cards(node: ft.Control) -> list[tuple[str, str, str]]:
    """(label, count, colour) of each metric card: its label is the first
    text it renders."""
    return [
        (_texts(card)[0], card.value_text.value, card.value_text.color)
        for card in _of_type(node, MetricCard)
    ]


def _dots(node: ft.Control) -> dict[str, str]:
    """label -> colour for every house status dot in the tree."""
    return {dot.label: dot.color for dot in _of_type(node, StatusDot)}


MUTED = ft.Colors.ON_SURFACE_VARIANT


def _preview(**changes: Any) -> ft.Control:
    """The review of ``PREVIEW``, less or more what ``changes`` says."""
    return import_preview_body({**PREVIEW, **changes}, "export.csv")


PREVIEW: dict[str, Any] = {
    "rows_total": 18343,
    "rows_inserted": 32,
    "rows_updated": 4,
    "rows_duplicate": 18261,
    "rows_skipped": 50,
    "rows_error": 2,
    "insert_date_start": "2026-07-29",
    "insert_date_end": "2026-08-06",
    "inserts_by_account": {
        "TOTAL CHECKING (CHASE)": 13,
        "AMEX": 9,
        "CLASSIC CHECKING (HVCU)": 7,
        "Citizens Bank Mortgage": 1,
    },
    "new_accounts": ["CHASE SAVINGS"],
    "new_categories": ["Bills & Utilities:Streaming"],
    "category_kept_count": 3,
    "edits": [
        {
            "transaction_id": 1,
            "date": "2026-08-01",
            "amount": -2486,
            "name": "Netflix",
            "changes": ["name: 'NETFLIX.COM' -> 'Netflix'"],
        }
    ],
}


class TestTheReview:
    def test_every_count_and_name_reaches_the_screen(self) -> None:
        """The whole point of a dry run. A dropped count is a lie of
        omission, and this dialog's job is to have none. A commit that
        quietly mints an account is the complaint it exists to answer, so
        the names go on screen, not a count - and the layout and target
        account are the one line that catches a statement aimed at the
        wrong account."""
        body = _preview(
            layout="Chase Credit Card", account_name="Amex Blue Cash Preferred"
        )
        rendered = " ".join(_texts(body))
        for shown in (
            *(f"{count:,}" for count in (32, 4, 18261, 50, 2, 18343)),
            "export.csv",
            "Chase Credit Card",
            "Amex Blue Cash Preferred",
            "CHASE SAVINGS",
            "Bills & Utilities:Streaming",
            "Nothing has been written",
        ):
            assert shown in rendered, f"{shown} missing from the body"

    def test_only_the_ledger_outcomes_are_cards(self) -> None:
        """A skipped row must not wear the same chrome as one that lands: a
        card is the dialog's way of saying "this reaches your ledger". The
        biggest number is also the least interesting, what did NOT happen,
        so it is never accented."""
        body = _preview()
        assert _cards(body) == [
            ("To add", "32", Theme.Colors.SUCCESS),
            ("To update", "4", Theme.Colors.WARNING),
            ("Already have", "18,261", MUTED),
        ]
        dots = _dots(body)
        assert dots["50 scheduled"] == Theme.Colors.WARNING
        assert dots["2 errors"] == Theme.Colors.ERROR
        assert "3 categories kept" in dots
        assert not any("removed" in label for label in dots)
        # A chip's outline is a box, which is the metric cards' own signal.
        # Tag stays for the "Account" / "Category" kind markers.
        tagged = [t for tag in _of_type(body, Tag) for t in _texts(tag)]
        assert not any("scheduled" in t or "error" in t or "kept" in t for t in tagged)

    def test_a_zero_stays_muted(self) -> None:
        """Nothing happened, so nothing should catch the eye - a coloured
        zero is an alarm for a non-event."""
        quiet = _preview(rows_updated=0, rows_skipped=0, rows_error=0)
        _add, update, _have = _cards(quiet)
        assert update == ("To update", "0", MUTED)
        dots = _dots(quiet)
        assert (dots["0 scheduled"], dots["0 errors"]) == (MUTED, MUTED)

    @pytest.mark.parametrize(
        "body",
        [
            pytest.param(
                lambda: import_preview_body({"rows_total": 0}, "e.csv"), id="review"
            ),
            pytest.param(lambda: import_summary_body({"rows_total": 0}), id="summary"),
        ],
    )
    def test_a_file_that_changes_nothing_still_builds(
        self, body: Callable[[], ft.Control]
    ) -> None:
        """A builder that needs a non-empty preview would raise instead of
        saying so."""
        assert [count for _label, count, _color in _cards(body())] == ["0", "0", "0"]


def test_rows_of_a_removed_account_are_counted_and_named() -> None:
    """An ignored row must not vanish: the dot counts them and the
    Staying-out section names the account, or the reader concludes the
    import simply lost 23 rows."""
    ignored = {"rows_ignored": 23, "removed_accounts": ["X017 AUDI A6"]}
    body = _preview(**ignored)
    rendered = " ".join(_texts(body))
    assert "Staying out" in rendered
    assert "X017 AUDI A6" in rendered
    summary = import_summary_body({**PREVIEW, **ignored})
    for shown in (body, summary):
        assert "23 from removed accounts" in _dots(shown)


class TestAccountBreakdown:
    def test_accounts_are_ranked_largest_first(self) -> None:
        (card,) = _of_type(_preview(), RankedBarCard)
        rendered = _texts(card)
        named = [text for text in rendered if text in PREVIEW["inserts_by_account"]]
        assert named == list(PREVIEW["inserts_by_account"])
        assert {"13", "9", "7", "1"} <= set(rendered)

    def test_a_single_account_gets_no_breakdown(self) -> None:
        """One bar is not a ranking, it is a restatement of "To add"."""
        assert not _of_type(_preview(inserts_by_account={"AMEX": 32}), RankedBarCard)


class TestLayoutStaysBounded:
    def test_no_stretch_row_without_a_bounded_height(self) -> None:
        """A Row that stretches its children needs a height to stretch TO.

        Given an unbounded one - a ``tight`` Column is unbounded - Flutter
        cannot lay the Row out, and Flet's release build paints NOTHING
        rather than an error: the dialog opened with its title, its
        subtitle, and then a tall empty panel. Silent, and invisible to
        every other test here, since the control tree it asserts on is
        built correctly and simply never renders.
        """
        for row in _of_type(_preview(), ft.Row):
            if row.vertical_alignment != ft.CrossAxisAlignment.STRETCH:
                continue
            assert row.height is not None or row.expand, (
                "a STRETCH Row needs height= or expand=, or it renders blank"
            )


@pytest.mark.parametrize(
    ("changes", "shown"),
    [
        # Two full dates overflow a card's caption and wrap, which makes that
        # card taller than the two beside it.
        pytest.param({}, "Jul 29 to Aug 6, 2026", id="one_year_is_said_once"),
        # Both, exactly when the year is the surprising part.
        pytest.param(
            {"insert_date_start": "2025-12-28", "insert_date_end": "2026-01-03"},
            "Dec 28, 2025 to Jan 3, 2026",
            id="across_a_year",
        ),
        pytest.param(
            {"insert_date_start": "2026-08-06"}, "Aug 6, 2026", id="a_single_day"
        ),
        pytest.param({"rows_inserted": 0}, "New transactions", id="nothing_added"),
    ],
)
def test_the_days_the_new_rows_fall_on(changes: dict[str, Any], shown: str) -> None:
    add, *_ = _of_type(_preview(**changes), MetricCard)
    assert shown in _texts(add)


RESULT: dict[str, Any] = {
    "batch_id": 8,
    "rows_total": 18343,
    "rows_inserted": 32,
    "rows_updated": 4,
    "rows_duplicate": 18261,
    "rows_skipped": 50,
    "rows_error": 2,
}


class TestSummary:
    def test_it_shows_the_reviews_numbers_in_the_past_tense(self) -> None:
        """A reader compares the two screens, so they must not drift into
        disagreeing. The review says what WILL happen; by the time this
        opens it already has, so its "nothing has been written" footer
        would be a lie here."""
        body, review = import_summary_body(RESULT), import_preview_body(RESULT, "e.csv")
        assert _cards(body) == [
            ("Added", "32", Theme.Colors.SUCCESS),
            ("Updated", "4", Theme.Colors.WARNING),
            ("Already had", "18,261", MUTED),
        ]
        assert [c[1:] for c in _cards(body)] == [c[1:] for c in _cards(review)]
        dots = _dots(body)
        assert dots["50 scheduled"] == Theme.Colors.WARNING
        assert dots["2 errors"] == Theme.Colors.ERROR
        assert set(dots) <= set(_dots(review))
        rendered = " ".join(_texts(body))
        assert "18,343" in rendered
        assert "Nothing has been written" not in rendered

    def test_neither_dialogs_cards_carry_an_icon(self) -> None:
        """``MetricCard`` takes an icon, and across the whole dashboard
        exactly nothing passes one. A card with a glyph beside its label
        does not read as emphasis, it reads as a different component."""
        cards = [
            card
            for body in (_preview(), import_summary_body(RESULT))
            for card in _of_type(body, MetricCard)
        ]
        assert len(cards) == 6
        assert not [icon for card in cards for icon in _of_type(card, ft.Icon)]


class TestIdenticalFile:
    """The third state of the same dialog: a file already imported, byte
    for byte. It is a dead end - one button, nothing to decide - so it
    stays small, but it belongs to the same family and uses the same
    vocabulary rather than falling back to a paragraph of prose."""

    def test_it_says_why_nothing_was_done_in_dots_not_cards(self) -> None:
        """ "0 changes" alone reads as a failed import: that this exact file
        was already imported is the whole message. Nothing lands, so nothing
        earns a card, and a no-op is not a warning, so no dot catches the
        eye."""
        body = import_up_to_date_body(
            {"rows_total": 18343, "identical_batch_id": 7}, "export.csv"
        )
        rendered = " ".join(_texts(body))
        for said in (
            "export.csv",
            "18,343",
            "Nothing has been written",
            "lready imported",
        ):
            assert said in rendered
        assert not _of_type(body, MetricCard)
        dots = _dots(body)
        assert "0 changes" in dots
        assert set(dots.values()) == {ft.Colors.ON_SURFACE_VARIANT}


class TestTheFootnoteWraps:
    """A note in a Row gets unbounded width, so it runs off the panel
    instead of wrapping inside it. The review dialog's note is short
    enough to have hidden this; the identical-file one is not, and ran
    clean off the right edge mid-sentence.

    Pinned structurally rather than by measuring text: the fix is that
    the note is width-constrained by an expanding parent, and that is
    exactly what would get dropped by an innocent-looking refactor.
    """

    def test_every_dialog_constrains_its_footnote(self) -> None:
        """And its icon sits with the first line: centred against a note
        that wraps to two, it floats into the gap between them."""
        for body in (
            _preview(),
            import_up_to_date_body(
                {"rows_total": 18343, "identical_batch_id": 7}, "export.csv"
            ),
        ):
            rows = [
                row
                for row in _of_type(body, ft.Row)
                if any(
                    isinstance(c, ft.Icon) and c.name == ft.Icons.INFO_OUTLINE
                    for c in (row.controls or [])
                )
            ]
            assert rows, "no footnote found"
            for row in rows:
                assert any(getattr(c, "expand", None) for c in (row.controls or [])), (
                    "the footnote text is unbounded and will overflow"
                )
                assert row.vertical_alignment == ft.CrossAxisAlignment.START


class TestInvestmentTargetOptions:
    """The account picker inside the investment-import dialog: existing
    brokerage accounts plus a create-new entry, never a dead end."""

    ACCOUNTS = [
        {"id": 1, "name": "Chase Checking", "account_type": "checking"},
        {"id": 2, "name": "Traditional IRA", "account_type": "brokerage"},
        {"id": 3, "name": "HSA Investments", "account_type": "brokerage"},
        {"id": 4, "name": "House", "account_type": "property"},
    ]

    # Importing a ledger while a checking account happens to be selected must
    # not aim the trades at the checking account.
    @pytest.mark.parametrize(("selected", "default"), [(3, "3"), (1, "new")])
    def test_only_investment_accounts_are_offered(
        self, selected: int, default: str
    ) -> None:
        options, picked = investment_target_options(self.ACCOUNTS, selected)
        labels = [label for _key, label in options]
        assert "Traditional IRA" in labels
        assert "HSA Investments" in labels
        assert "Chase Checking" not in labels
        assert "House" not in labels
        assert picked == default

    def test_create_new_is_always_offered(self) -> None:
        options, default = investment_target_options([], None)
        assert options == [("new", "Create a new account...")]
        # With nothing to pick, creating is the default, not an error.
        assert default == "new"


class TestInvestmentPreviewBody:
    """The ledger preview rows: name in primary ink, shares muted, value
    as the right-aligned figure - and a total, because 'how much is in
    there' is the first question a finance import should answer."""

    PREVIEW = {
        "activities_parsed": 7,
        "first_date": "2022-02-17",
        "last_date": "2024-12-13",
        "total_value": 373_230,
        "positions": [
            {"name": "Schwab Small Cap Index", "shares": 55.85, "value": 212_230},
            {"name": "Vanguard Total Int Stk Idx Adm", "shares": 0.0, "value": 0},
        ],
    }

    def test_each_figure_has_its_weight_and_the_total_closes_the_column(self) -> None:
        """In teal, and the LAST value rendered: where the eye lands after
        scanning the column, not in the header."""
        shown = {
            t.value: (i, t)
            for i, t in enumerate(_walk(investment_import_preview_body(self.PREVIEW)))
            if isinstance(getattr(t, "value", None), str)
        }
        (_, name), (_, shares) = shown["Schwab Small Cap Index"], shown["55.850 shares"]
        (value_at, value), (total_at, total) = shown["$2,122.30"], shown["$3,732.30"]
        assert isinstance(name, PrimaryText)
        assert shares.color == MUTED
        assert not isinstance(value, SecondaryText)
        assert total.color == Theme.Colors.PRIMARY
        assert total_at > value_at


class TestUpToDateFile:
    """A DIFFERENT file whose every row is already stored is the same
    dead end as a byte-identical one: nothing to decide, so no Import
    button may be offered. Same family, same one-button shape."""

    UP_TO_DATE: dict[str, Any] = {
        "rows_total": 207,
        "rows_inserted": 0,
        "rows_updated": 0,
        "rows_error": 0,
    }

    def test_zero_changes_means_nothing_to_import(self) -> None:
        assert nothing_to_import(self.UP_TO_DATE)
        assert nothing_to_import({"identical_batch_id": 7})
        assert not nothing_to_import({**self.UP_TO_DATE, "rows_inserted": 3})
        assert not nothing_to_import({**self.UP_TO_DATE, "rows_updated": 1})
        # A file with parse errors deserves the full review, not a shrug.
        assert not nothing_to_import({**self.UP_TO_DATE, "rows_error": 2})

    def test_the_body_says_up_to_date_not_identical(self) -> None:
        body = import_up_to_date_body(self.UP_TO_DATE, "export.csv")
        dots = _dots(body)
        assert "up to date" in dots
        assert "identical file" not in dots
        assert not _of_type(body, MetricCard)

    def test_the_identical_case_keeps_its_own_words(self) -> None:
        body = import_up_to_date_body(
            {"rows_total": 5, "identical_batch_id": 7}, "export.csv"
        )
        assert "identical file" in _dots(body)
