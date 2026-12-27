"""Tests for AI analytics tab utility functions."""

import pytest

from app.components.frontend.dashboard.modals.agents_tab import (
    ACTIVE_DEFAULT_KEY,
    agent_edit_payload,
    agent_row_cells,
    category_options,
    model_options,
)
from app.components.frontend.dashboard.modals.ai_analytics_tab import (
    _get_success_rate_color,
    sentiment_chart_sections,
)
from app.components.frontend.dashboard.modals.ai_analytics_tab.activity import (
    _detail,
    _format_duration,
)
from app.components.frontend.theme import AegisTheme as Theme
from app.core.formatting import format_cost, format_number
from tests.components.frontend._tree import texts


@pytest.mark.parametrize(
    ("cost", "shown"),
    [
        (0, "$0.000000"),
        (0.000001, "$0.000001"),
        (0.000015, "$0.000015"),
        (5.0, "$5.0000"),
        (123.4567, "$123.4567"),
    ],
)
def test_a_cost_under_a_cent_keeps_six_decimals(cost: float, shown: str) -> None:
    assert format_cost(cost) == shown


@pytest.mark.parametrize(
    ("number", "shown"),
    [
        (0, "0"),
        (999, "999"),
        (1000, "1,000"),
        (1_000_000, "1,000,000"),
        (1_234_567_890, "1,234,567,890"),
    ],
)
def test_a_number_is_grouped_by_thousands(number: int, shown: str) -> None:
    assert format_number(number) == shown


@pytest.mark.parametrize(
    ("rate", "color"),
    [
        (100.0, Theme.Colors.SUCCESS),
        (95.0, Theme.Colors.SUCCESS),
        (94.9, Theme.Colors.WARNING),
        (80.0, Theme.Colors.WARNING),
        (79.9, Theme.Colors.ERROR),
        (0.0, Theme.Colors.ERROR),
    ],
)
def test_a_success_rate_is_coloured_by_its_band(rate: float, color: str) -> None:
    assert _get_success_rate_color(rate) == color


class TestSentimentChartSections:
    """Tests for the sentiment distribution -> pie chart mapping."""

    def test_maps_nonzero_values_with_share_labels(self) -> None:
        sections = sentiment_chart_sections(
            {
                "distribution": {
                    "positive": 3,
                    "neutral": 0,
                    "negative": 1,
                    "frustrated": 0,
                }
            }
        )

        assert [s["value"] for s in sections] == [3, 1]
        assert sections[0]["label"] == "Positive (75%)"
        assert sections[1]["label"] == "Negative (25%)"

    def test_empty_distribution_yields_no_sections(self) -> None:
        assert sentiment_chart_sections({}) == []
        assert sentiment_chart_sections({"distribution": {"positive": 0}}) == []


class TestAgentRowCells:
    """Tests for the agents tab row/detail mapping (pure functions)."""

    def test_row_cells(self) -> None:
        cells = agent_row_cells(
            {
                "slug": "support",
                "name": "Support",
                "model_id": "gpt-4o",
                "tools": ["a", "b"],
                "context_modules": ["m"],
            }
        )

        assert cells == ["Support", "gpt-4o", "2", "1"]

    def test_defaults_for_sparse_agent(self) -> None:
        assert agent_row_cells({}) == ["", "active default", "0", "0"]

    def test_edit_payload_parses_and_normalizes(self) -> None:
        payload = agent_edit_payload(
            name="  Assistant ",
            description="",
            category="general",
            model_id="",
            temperature=0.204,
            max_tokens="512",
            system_prompt="You are helpful.",
            is_active=True,
        )

        assert payload["name"] == "Assistant"
        assert payload["description"] is None
        assert payload["model_id"] is None  # empty = active default
        assert payload["temperature"] == 0.2  # slider value rounded
        assert payload["max_tokens"] == 512
        assert payload["is_active"] is True

    def test_edit_payload_rejects_bad_numbers(self) -> None:
        with pytest.raises(ValueError):
            agent_edit_payload(
                name="A",
                description="",
                category="",
                model_id="",
                temperature=0.7,
                max_tokens="lots",
                system_prompt="x",
                is_active=True,
            )

    def test_category_options_merge_defaults_and_in_use(self) -> None:
        options = category_options(
            [{"category": "billing"}, {"category": None}], current="custom"
        )
        keys = [key for key, _text in options]

        assert "general" in keys
        assert "billing" in keys
        assert "custom" in keys
        assert keys == sorted(keys)

    def test_model_options_start_with_active_default(self) -> None:
        options = model_options(
            [{"model_id": "gpt-4o"}, {"model_id": "gpt-4o"}],
            current="claude-sonnet-5",
        )

        # A non-empty sentinel key: Flet renders an empty key as blank.
        assert options[0] == (ACTIVE_DEFAULT_KEY, "(active default)")
        assert ACTIVE_DEFAULT_KEY != ""
        keys = [key for key, _text in options[1:]]
        # The current pin is present even when absent from the catalog,
        # and catalog duplicates collapse.
        assert keys == ["claude-sonnet-5", "gpt-4o"]


class TestWhatTheLedgerCouldNotShow:
    """Duration, cache and tool counts render, and absent ones read as a dash.

    Every one of these columns is nullable: rows written before they
    existed carry NULL, and so does any path that does not time itself.
    Rendering those as ``0`` would turn "nobody measured" into "it took
    no time", which is exactly the lie the nullable columns exist to
    avoid - so the dash is asserted, not assumed.
    """

    # The last: a local model answering slowly, the case the column is for.
    @pytest.mark.parametrize(
        ("ms", "shown"),
        [(None, "-"), (840, "840 ms"), (2400, "2.4 s"), (31500, "31.5 s")],
    )
    def test_a_duration_reads_in_the_unit_that_suits_it(
        self, ms: float | None, shown: str
    ) -> None:
        assert _format_duration(ms) == shown

    def test_the_drawer_survives_a_row_that_predates_every_new_column(self) -> None:
        """Historical rows are all-NULL here and must still render."""
        panel = _detail(
            {
                "timestamp": "2026-09-01T10:00:00+00:00",
                "model": "gpt-4o",
                "action": "chat",
                "cost": 0.01,
                "success": True,
            }
        )
        assert panel is not None

    def test_a_failed_call_shows_why_in_the_drawer(self) -> None:
        panel = _detail(
            {
                "timestamp": "2026-09-01T10:00:00+00:00",
                "success": False,
                "error_message": "rate limited",
                "duration_ms": 120.0,
                "tool_calls": 0,
            }
        )
        rendered = texts(panel)
        assert "rate limited" in rendered
        # Zero tool calls is a measurement and must not read as a dash.
        assert "Tool calls" in rendered
