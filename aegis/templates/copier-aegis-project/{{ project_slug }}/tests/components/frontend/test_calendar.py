"""The house month calendar.

Replaces ``ft.DatePicker``, which cannot be themed on Flet 0.28.3 without
crash-looping the page render. The dates it lays out are
``app.core.time``'s (``tests/core/test_time.py``).
"""

from datetime import date

from app.components.frontend.controls.calendar import CalendarPanel


class TestCalendarPanel:
    def test_it_opens_on_the_selected_month(self) -> None:
        panel = CalendarPanel(
            selected=date(2026, 8, 12), on_pick=lambda d: None, today=date(2026, 1, 1)
        )
        assert panel._heading.value == "August 2026"

    def test_it_opens_on_today_when_nothing_is_selected(self) -> None:
        panel = CalendarPanel(on_pick=lambda d: None, today=date(2026, 3, 4))
        assert panel._heading.value == "March 2026"

    def test_stepping_changes_the_month(self) -> None:
        panel = CalendarPanel(on_pick=lambda d: None, today=date(2026, 12, 4))
        panel._step(1)
        assert panel._heading.value == "January 2027"

    def test_picking_reports_the_date(self) -> None:
        picked: list[date] = []
        panel = CalendarPanel(on_pick=picked.append, today=date(2026, 8, 1))
        panel._pick(date(2026, 8, 19))
        assert picked == [date(2026, 8, 19)]
