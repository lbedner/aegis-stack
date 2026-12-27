"""The Budget panel's assembly layer: canned API payload in, control
tree out.

The pieces (`compact_budget_row`, `one_time_section`, the toggle) have
their own tests; this drives ``_render`` itself - the wiring that
decides which sections exist. Both recent UI regressions (the one-offs
popup wiring, sections dropped from the page) lived exactly here, in
code no test executed. Payloads come from ``_payloads`` (the real
schemas), so a renamed field breaks these before it breaks the app.
"""

from types import SimpleNamespace
from typing import Any

from tests.components.frontend._fakes import FakePage, tap
from tests.components.frontend._payloads import (
    bucket,
    budget_line,
    budget_stats,
    budget_summary,
)
from tests.components.frontend._tree import rendered, walk


def _tipped(node: Any, tooltip: str) -> list[Any]:
    """The controls in the tree wearing ``tooltip``."""
    return [n for n in walk(node) if getattr(n, "tooltip", None) == tooltip]


def _panel(summary: dict[str, Any]) -> Any:
    from app.components.frontend.dashboard.modals.finance_modal.budget_panel.panel import (
        BudgetPanel,
    )

    panel = BudgetPanel(page=None)  # type: ignore[arg-type]
    panel._summary = summary
    return panel


class TestTheLimitsPage:
    def test_a_flexible_line_reaches_the_page(self) -> None:
        panel = _panel(
            budget_summary(
                buckets=[
                    bucket(
                        "flexible",
                        [budget_line(category_name="Food & Dining:Groceries")],
                    )
                ]
            )
        )
        panel._render()

        page_text = rendered(panel._body.content)
        assert "Food & Dining:Groceries" in page_text

    def test_commitments_hide_behind_the_toggle(self) -> None:
        summary = budget_summary(
            buckets=[
                bucket("flexible", [budget_line()]),
                bucket(
                    "fixed",
                    [budget_line(id=2, category_name="Rent", allocated_amount=185_000)],
                ),
            ]
        )
        panel = _panel(summary)
        panel._render()
        collapsed = rendered(panel._body.content)

        panel._show_commitments = True
        panel._render()
        expanded = rendered(panel._body.content)

        assert "Rent" not in collapsed
        assert "Rent" in expanded
        assert "already committed" in collapsed  # the toggle line stays

    def test_the_one_time_section_appears_only_when_it_has_rows(self) -> None:
        """The section that silently fell off the page once: present with
        a one-off plan, absent - not an empty shell - without one."""
        with_plan = budget_summary(
            buckets=[
                bucket("flexible", [budget_line()]),
                bucket(
                    "one_time",
                    [
                        budget_line(
                            id=3,
                            payee_label="Dentist",
                            allocated_amount=230_000,
                            spent_amount=0,
                            due_date="2026-09-10",
                        )
                    ],
                ),
            ]
        )
        panel = _panel(with_plan)
        panel._show_commitments = True
        panel._render()
        assert "Dentist" in rendered(panel._body.content)

        panel = _panel(budget_summary())
        panel._show_commitments = True
        panel._render()
        assert "One-time" not in rendered(panel._body.content)

    def test_the_stats_strip_reads_the_payload(self) -> None:
        panel = _panel(
            budget_summary(stats=budget_stats(fixed_total=220_000, fixed_count=12))
        )
        panel._render()

        strip = rendered(panel._stats.content)
        assert "$2,200.00" in strip
        assert "12 bills" in strip

    def test_a_line_opens_its_own_editor(self) -> None:
        """Budgets are adjustable in place - that is the whole "tune it and
        watch the month react" loop."""
        line = budget_line(id=7)
        panel = _panel(budget_summary(buckets=[bucket("flexible", [line])]))
        opened: list[Any] = []
        panel._open_edit_limit = opened.append
        panel._render()

        (bar,) = _tipped(panel._body.content, "Change this limit")
        bar.on_click(None)

        assert [row["id"] for row in opened] == [7]

    def test_a_negative_month_offers_its_trims(self) -> None:
        trim = {"label": "Dining", "cut": 5_000, "allocated_amount": 20_000}
        panel = _panel(budget_summary(trims=[trim]))
        panel._render()
        assert "Free up $50.00 across 1 row to break even" in rendered(panel._body)

        panel = _panel(budget_summary())
        panel._render()
        assert "Close the gap" not in rendered(panel._body)


class TestTheHeader:
    """It spends its height on numbers, not prose."""

    def test_its_explainer_and_months_share_the_title_row(self) -> None:
        panel = _panel(budget_summary())
        panel._outlook = [{"start_balance": 120_000}]
        panel._render()

        title_row = panel.content.controls[0]
        assert "Now $1,200" in rendered(title_row)
        assert "Now $1,200" not in rendered(panel._stats)
        assert "Your plan checked against" not in rendered(panel)
        tips = [str(getattr(n, "tooltip", "")) for n in walk(title_row)]
        assert any(tip.startswith("Your plan checked against") for tip in tips)

    async def test_the_verdict_opens_on_the_stats_it_was_drawn_from(self) -> None:
        panel = _panel(budget_summary(stats=budget_stats(month_net=-24_200)))
        panel.page = page = FakePage()
        opened: list[Any] = []
        panel._stat_detail = SimpleNamespace(
            open_at=lambda *shown: opened.append(shown)
        )
        panel._render()

        *_, verdict = _tipped(panel._stats, "Click for the breakdown")
        verdict.on_tap_down(tap())
        ((handler, args),) = page.tasks
        await handler(*args)

        ((_event, title, rows),) = opened
        assert title == "The month, line by line"
        assert (rows[-1]["label"], rows[-1]["value"]) == ("This month", -24_200)
