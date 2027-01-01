"""Jinja filters: the only place templates format money, dates, percents.

Amounts arrive from the finance service as integer minor units with a
currency code; ``money`` is the port of the Flet ``_usd`` helper widened
to honour the code.
"""

from collections.abc import Callable
from datetime import date, datetime
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from markupsafe import Markup
import pytest

from app.components.web_frontend import overseer_code
from app.components.web_frontend.filters import (
    cents_to_input,
    exactly,
    loudness,
    message,
    money_to_cents,
)
from app.components.web_frontend.markup import plain_lines
from app.components.web_frontend.rendering import templates
from app.services.system.models import ComponentStatus
from tests.web.dom import none, one, select, text
from tests.web.overseer import page_html, sign_in, status_with


@pytest.fixture
def money() -> Callable[..., str]:
    return templates.env.filters["money"]


@pytest.fixture
def pct() -> Callable[..., str]:
    return templates.env.filters["pct"]


def test_tones_sort_by_what_wants_a_look_first() -> None:
    tones = ["ok", "nonesuch", "muted", "error", "accent", "warn"]

    assert sorted(tones, key=loudness) == [
        "error",
        "warn",
        "accent",
        "muted",
        "ok",
        "nonesuch",
    ]


class TestMoney:
    @pytest.mark.parametrize(
        ("cents", "expected"),
        [
            (123456, "$1,234.56"),
            (5, "$0.05"),
            (-5, "-$0.05"),
            (-123456, "-$1,234.56"),
            (0, "$0.00"),
            (None, "$0.00"),
        ],
    )
    def test_dollars_unless_it_says_otherwise(
        self, money: Callable[..., str], cents: int | None, expected: str
    ) -> None:
        assert money(cents) == expected

    @pytest.mark.parametrize(
        ("minor", "currency", "expected"),
        [
            (100, "EUR", "€1.00"),
            (100, "GBP", "£1.00"),
            (1500, "JPY", "¥1,500"),  # no cents to it
            (100, "CHF", "CHF 1.00"),  # no symbol: its code
        ],
    )
    def test_another_currency_reads_as_its_own(
        self, money: Callable[..., str], minor: int, currency: str, expected: str
    ) -> None:
        assert money(minor, currency) == expected


@pytest.mark.parametrize(
    ("when", "said"),
    [
        (date(2026, 7, 15), "Jul 15"),  # this year's drops the year
        (date(2025, 12, 31), "Dec 31, 2025"),
        ("2026-07-15", "Jul 15"),
        (datetime(2026, 7, 15, 13, 5), "Jul 15"),
        # A monthly series is dated by its month (a chart she draws): it
        # reads as the month, not a raw key or a made-up day.
        ("2026-04", "Apr"),
        ("2025-12", "Dec 2025"),
        (None, ""),
        ("", ""),
    ],
)
def test_a_short_date(when: date | str | None, said: str) -> None:
    short_date: Callable[..., str] = templates.env.filters["short_date"]
    assert short_date(when, today=date(2026, 9, 7)) == said


class TestPct:
    @pytest.mark.parametrize(
        ("ratio", "digits", "expected"),
        [(0.153, 0, "15%"), (0.153, 1, "15.3%"), (1.0, 0, "100%"), (0, 0, "0%")],
    )
    def test_formats_a_ratio(
        self, pct: Callable[..., str], ratio: float, digits: int, expected: str
    ) -> None:
        assert pct(ratio, digits) == expected

    def test_blank_stays_blank(self, pct: Callable[..., Any]) -> None:
        assert pct(None) == ""


class TestMoneyRoundTrip:
    def test_money_to_cents_reads_what_people_type(self) -> None:
        assert money_to_cents("$1,200.50") == 120_050
        assert money_to_cents(" 12 ") == 1_200
        assert money_to_cents("") == 0
        assert money_to_cents("lots") is None

    def test_cents_to_input_is_the_inverse_for_form_values(self) -> None:
        assert cents_to_input(350_000_00) == "350,000.00"
        assert cents_to_input(None) == ""
        assert money_to_cents(cents_to_input(1_250_50)) == 1_250_50


class TestMarkdown:
    """One renderer for anything a model wrote.

    A chat reply, a generated report and a long-form field are all model
    markdown. Rendering them in the browser instead means a second, weaker
    implementation that drifts from this one, and the escaping has to be
    earned again there.
    """

    @pytest.fixture
    def markdown(self) -> Callable[..., str]:
        return templates.env.filters["markdown"]

    def test_the_things_a_model_actually_writes(
        self, markdown: Callable[..., str]
    ) -> None:
        """Headings, tables and fenced code are exactly what a
        regex-and-replace renderer in the browser gets wrong."""
        out = markdown(
            "# Head\n\n"
            "| a | b |\n|---|---|\n| 1 | 2 |\n\n"
            "```python\nx = 1\n```\n\n"
            "- one\n- two\n"
        )

        assert text(one(out, "h1")) == "Head"
        assert [text(cell) for cell in select(out, "table td")] == ["1", "2"]
        assert text(one(out, "pre")) == "x = 1"
        assert [text(item) for item in select(out, "ul li")] == ["one", "two"]

    def test_fenced_code_is_highlighted_by_its_language(
        self, markdown: Callable[..., str]
    ) -> None:
        out = markdown("```python\ndef upgrade():\n    pass\n```")
        keywords = [text(span) for span in select(out, ".highlight pre span.k")]
        assert "def" in keywords
        assert "pass" in keywords

    @pytest.mark.parametrize(
        "source",
        [
            "[x](javascript:alert(1))",
            "[x](JaVaScRiPt:alert(1))",
            "<javascript:alert(1)>",
            "[x](vbscript:msgbox(1))",
            "[x](data:text/html,hi)",
        ],
    )
    def test_a_link_that_would_run_as_script_leads_nowhere(
        self, markdown: Callable[..., str], source: str
    ) -> None:
        """A model's answer is read by an admin, signed in: a link in it
        opens a page or writes a mail, and nothing else."""
        assert [a.get("href") for a in select(markdown(source), "a")] == [""]

    def test_a_link_to_a_page_or_a_mailbox_is_kept(
        self, markdown: Callable[..., str]
    ) -> None:
        out = markdown(
            "[a](https://example.com/a?b=1) [b](/overseer) [c](mailto:a@example.com)"
        )
        assert [a.get("href") for a in select(out, "a")] == [
            "https://example.com/a?b=1",
            "/overseer",
            "mailto:a@example.com",
        ]

    def test_fence_options_never_reach_the_formatter(
        self, markdown: Callable[..., str]
    ) -> None:
        """marko's stock extension feeds ``key=value`` after the language
        into Pygments; ``full`` would emit a whole document, ``cssfile``
        would write to disk. Model markdown must not steer either."""
        out = markdown('```python full=true,title="x"\nx = 1\n```')
        assert "<html" not in out and "<style" not in out

    def test_a_line_of_the_apps_code_links_to_it(
        self, markdown: Callable[..., str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A path the Code page shows, set as code (with its line or not),
        opens there; one it does not show stays code."""
        monkeypatch.setattr(overseer_code, "enabled", lambda: True)
        out = markdown(
            "At `app/core/cache.py:10`, `app/core/cache.py` and `app/no.py`."
        )
        links = select(out, "a")
        assert [link.get("href") for link in links] == [
            overseer_code.line_url("app/core/cache.py", 10),
            overseer_code.Scope().url("app/core/cache.py"),
        ]
        assert [text(link) for link in links] == [
            "app/core/cache.py:10",
            "app/core/cache.py",
        ]
        assert "<code>app/no.py</code>" in out

    def test_code_stays_code_while_the_code_page_is_off(
        self, markdown: Callable[..., str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(overseer_code, "enabled", lambda: False)
        assert "<a" not in markdown("`app/core/cache.py:10`")

    @pytest.mark.parametrize(
        "source",
        [
            "```html\n<script>alert(1)</script>\n```",
            "<script>alert(1)</script>",
            "hello <img src=x onerror=alert(1)> there",
        ],
        ids=["fenced", "raw", "inline"],
    )
    def test_html_is_shown_not_run(
        self, markdown: Callable[..., str], source: str
    ) -> None:
        """The model can format, never inject. This is why the renderer
        carries an escaping mixin instead of using marko bare."""
        out = markdown(source)
        none(out, "script, img")
        assert "alert(1)" in text(one(f"<section>{out}</section>", "section"))

    def test_empty_input_is_not_an_error(self, markdown: Callable[..., str]) -> None:
        assert markdown(None) == ""
        assert markdown("") == ""

    def test_a_source_on_its_own_is_highlighted_whole(self) -> None:
        """A traceback is source, not markdown: a fence it quotes does not
        end it early, and the HTML in it stays text."""
        highlight: Callable[..., str] = templates.env.filters["highlight"]
        out = highlight(
            "Traceback (most recent call last):\n````\n<b>x</b>\nValueError: bad",
            "pytb",
        )
        assert text(select(out, ".highlight .gr")[-1]) == "ValueError"
        assert "<b>" not in out

    def test_plain_lines_numbers_every_line_and_escapes_html(self) -> None:
        out = plain_lines("<b>1</b>\nplain\n")
        assert "<b>" not in out and "&lt;b&gt;1&lt;/b&gt;" in out
        assert [s.get("id") for s in select(out, ".highlight [id^='L-']")] == [
            "L-1",
            "L-2",
        ]
        assert [text(n) for n in select(out, ".highlight .linenos")] == ["1", "2"]
        assert [
            s.get("id") for s in select(plain_lines(""), ".highlight [id^='L-']")
        ] == ["L-1"]


class TestHealthTone:
    @pytest.mark.parametrize(
        ("state", "tone"),
        [
            ("healthy", "ok"),
            ("warning", "warn"),
            ("unhealthy", "error"),
            ("info", "muted"),
        ],
    )
    def test_maps_every_status(self, state: str, tone: str) -> None:
        tone_of: Callable[[str], str] = templates.env.filters["health_tone"]
        assert tone_of(state) == tone


class TestDocstringFacts:
    """Detail rows show docstrings (middleware, hooks, tasks); their RST
    ``literals`` read as code, not as doubled backticks."""

    def _render(self, value: object) -> str:
        macro = templates.env.from_string(
            '{% from "components/macros/layout.html" import facts %}'
            "{{ facts([('Description', value)]) }}"
        )
        return macro.render(value=value)

    def test_double_backticks_become_code(self) -> None:
        html = self._render("Pure ASGI (not ``BaseHTTPMiddleware``): fast.")
        assert "``" not in html
        assert [text(c) for c in select(html, "dd code")] == ["BaseHTTPMiddleware"]

    def test_markup_values_render_as_given(self) -> None:
        html = self._render(Markup('<code id="url">sqlite:///x</code>'))
        assert text(select(html, "dd #url")[0]) == "sqlite:///x"

    def test_the_rest_is_still_escaped(self) -> None:
        html = self._render("<b>``x``</b>")
        assert not select(html, "dd b") and "&lt;b&gt;" in html


def test_a_message_sets_the_settings_and_secrets_it_names_as_code() -> None:
    """A health message naming a setting or secret (``BUILD_ID``, ships
    with every stack) shows it as a docstring shows a literal; an upper-case
    word nothing declares is left alone, and the rest is escaped."""
    html = f"<p>{message('BUILD_ID not set, OK <now>')}</p>"
    assert [text(code) for code in select(html, "code")] == ["BUILD_ID"]  # not OK
    assert "&lt;now&gt;" in html


def test_a_message_keeps_its_own_lines() -> None:
    """A driver's error is several lines (the statement it ran apart): each
    stays one, wherever the message shows."""
    found = message("database is locked\n[SQL: BEGIN]")
    html = f"<p>{found}</p>"
    assert len(select(html, "br")) == 1


def test_every_health_message_on_overseer_shows_the_names_it_mentions(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cards, the map and a page's heading go through the one filter."""
    named = ComponentStatus(name="observability", message="BUILD_ID is not set")
    sign_in(app, monkeypatch, status_with(named))
    for path in (
        "/overseer?view=cards",
        "/overseer/components/observability",
    ):
        html = page_html(TestClient(app), path)
        assert "BUILD_ID" in [text(code) for code in select(html, "code")], path


def test_exactly_is_a_pattern_for_that_text_alone() -> None:
    """Regex syntax escaped, nothing else: the browser compiles a pattern
    with the v flag, where a needless escape (``\\-``) is an error that
    drops the check."""
    assert exactly("12.00") == r"12\.00"
    assert exactly("my-app (1)") == r"my-app \(1\)"
