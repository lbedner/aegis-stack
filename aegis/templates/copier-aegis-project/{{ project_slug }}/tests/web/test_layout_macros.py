"""Layout macros: card, stat_tile, chart_panel, dialog, badge, dropdown, confirm."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.components.web_frontend.rendering import templates
from tests.web.dom import facts, none, one, select, text

IMPORT = (
    '{% from "components/macros/layout.html" '
    "import card, stat_tile, chart_panel, dialog, badge, menu_item, dropdown, "
    "confirm, progress, page_header, figures, stats_strip, ranked_rows, "
    "tab_bar, tab_item, chip, facts, stat_row, avatar %}"
)


def render(source: str, **context: object) -> str:
    return templates.env.from_string(IMPORT + source).render(**context)


class TestCard:
    def test_is_a_titled_section(self) -> None:
        html = render('{% call card("Top payees") %}<p id="body">x</p>{% endcall %}')
        section = one(html, "section")
        heading = one(section, "h2")
        assert text(heading) == "Top payees"
        assert section.get("aria-labelledby") == heading.get("id")
        one(section, "#body")

    def test_optional_subtitle(self) -> None:
        html = render('{% call card("Spending", "last 90 days") %}x{% endcall %}')
        assert "last 90 days" in text(one(html, "section p"))


class TestStatTile:
    def test_is_a_definition_pair(self) -> None:
        html = render('{{ stat_tile("Assets", "$100.00") }}')
        assert text(one(html, "dt")) == "Assets"
        assert text(one(html, "dd")) == "$100.00"

    def test_it_lights_on_hover_only_when_a_click_does_something(self) -> None:
        """A teal border says "click me": a tile given attributes to act on
        carries the card hover, a plain figure does not."""
        plain = render('{{ stat_tile("Assets", "$1") }}')
        acting = render('{{ stat_tile("Assets", "$1", attrs=\'hx-get="/x"\') }}')
        assert "hover-card" not in (one(plain, "div").get("class") or "").split()
        assert "hover-card" in (one(acting, "div").get("class") or "").split()

    def test_negative_tone_marks_the_value(self) -> None:
        """Red once a figure goes negative; nothing for healthy figures,
        so the one number in trouble stands out."""
        bad = render('{{ stat_tile("Net worth", "-$5.00", negative=True) }}')
        good = render('{{ stat_tile("Net worth", "$5.00") }}')
        assert "text-error" in (one(bad, "dd").get("class") or "")
        assert "text-error" not in (one(good, "dd").get("class") or "")

    def test_caption_and_attributes_make_a_clickable_cell(self) -> None:
        html = render(
            '{{ stat_tile("Bills", "$10.00", caption="3 bills", '
            'attrs=\'hx-get="/x/bills" hx-target="#dialog-body"\') }}'
        )
        tile = one(html, "div[hx-get]")
        assert tile.get("hx-target") == "#dialog-body"
        assert [text(dd) for dd in select(tile, "dd")] == ["$10.00", "3 bills"]


class TestChartPanel:
    DATA = {"labels": ["Jan", "Feb"], "series": [{"label": "Net", "values": [1, 2]}]}

    def test_a_titled_card_whose_canvas_carries_json_data(self) -> None:
        html = render(
            '{{ chart_panel("nw", "Net worth", "line", data) }}', data=self.DATA
        )
        canvas = one(html, "canvas[data-chart]")
        assert canvas.get("data-chart") == "line"
        payload = one(html, 'script[type="application/json"]')
        assert payload.get("id") == canvas.get("data-chart-data")
        assert json.loads(payload.text or "") == self.DATA

        assert text(one(html, "section h2")) == "Net worth"

        none(html, 'script:not([type="application/json"])')

    def test_drilldown_url_rides_the_canvas(self) -> None:
        html = render(
            '{{ chart_panel("sp", "Spending", "doughnut", data, drilldown="/overview/spending?days=90") }}',
            data=self.DATA,
        )
        assert one(html, "canvas").get("data-drilldown") == "/overview/spending?days=90"


class TestDialog:
    def test_is_a_native_dialog_with_a_way_out(self) -> None:
        dialog = one(render("{{ dialog() }}"), "dialog#dialog")
        one(dialog, "#dialog-body")
        one(dialog, "button[aria-label='Close']")

    def test_mounted_once_by_the_base_layout(self, shell: str) -> None:
        page = shell
        one(page, "dialog#dialog")
        one(page, "dialog#drawer")
        none(one(page, "main#app-content"), "dialog")
        assert len(select(page, "dialog")) == 2


class TestBadge:
    def test_tone_rides_a_data_attribute(self) -> None:
        html = render('{{ badge("Active", "ok") }}')
        badge = one(html, "[data-tone]")
        assert text(badge) == "Active" and badge.get("data-tone") == "ok"

    def test_no_tone_is_plain_text_without_a_dot(self) -> None:
        html = render('{{ badge("Jul 6") }}')
        none(html, "[data-tone] span")


class TestDropdown:
    def test_menu_items_are_the_menus_buttons(self) -> None:
        """What closes the menu (a click outside it, or on an item) is
        app.js's one listener, keyed on ``data-dropdown``
        (``tests/web/test_app_js_panels.py``)."""
        html = render(
            '{% call dropdown("More") %}'
            '{{ menu_item("Edit", \'hx-get="/x/edit" hx-target="#dialog-body"\') }}'
            '{{ menu_item("Remove", \'hx-delete="/x"\', danger=True) }}'
            "{% endcall %}"
        )
        details = one(html, "details[data-dropdown]")
        items = select(details, "[role=menu] li button")
        assert [text(i) for i in items] == ["Edit", "Remove"]
        assert items[0].get("hx-get") == "/x/edit"
        assert "text-error" in items[1].get("class")

    def test_a_row_with_nothing_to_offer_has_no_options(self) -> None:
        none(render("{% call dropdown(options=True) %} {% endcall %}"), "details")

    def test_a_menu_in_a_live_table_is_kept_by_its_key(self) -> None:
        html = render(
            '{% call dropdown(options=True, key="a/b") %}'
            '{{ menu_item("Use", "", vals={"model": "a/b"}) }}{% endcall %}'
        )
        assert one(html, "details").get("data-dropdown") == "a/b"
        assert one(html, "button").get("hx-vals") == '{"model": "a/b"}'


class TestConfirm:
    def test_no_template_asks_with_the_browser_s_popup(self) -> None:
        """Every confirmation is the app's own modal; the browser's
        ``hx-confirm`` box is unstyled and its button says OK."""
        root = Path(templates.env.loader.searchpath[0])
        asking = [p.name for p in root.rglob("*.html") if "hx-confirm" in p.read_text()]
        assert asking == []

    def test_destructive_verb_and_a_way_out(self) -> None:
        html = render(
            '{{ confirm("Remove Savings?", "It goes away.", "/accounts/3") }}'
        )
        button = one(html, '[hx-delete="/accounts/3"]')
        assert button.get("hx-swap") == "none"
        assert "Savings" in text(one(html, "h2"))
        one(html, 'button[type="button"]:not([hx-delete])')

    def test_post_variant(self) -> None:
        html = render('{{ confirm("Run?", "", "/jobs", label="Run", method="post") }}')
        assert one(html, '[hx-post="/jobs"]') is not None

    def test_a_question_is_a_column_not_the_dialog_s_width(self) -> None:
        one(render('{{ confirm("Remove it?", "", "/x") }}'), "[data-narrow]")


class TestProgress:
    def test_native_progress_clamped_to_the_unit_interval(self) -> None:
        assert one(render("{{ progress(0.25) }}"), "progress").get("value") == "0.25"
        assert (
            one(render('{{ progress(1.7, "error") }}'), "progress").get("value") == "1"
        )


class TestPageHeader:
    def test_title_subtitle_and_the_right_hand_side(self) -> None:
        html = render(
            '{% call page_header("Budget", "the month") %}<span id="r">x</span>{% endcall %}'
        )
        header = one(html, "header")
        assert text(one(header, "h1")) == "Budget" and "the month" in text(header)
        one(header, "#r")

    def test_a_section_may_name_itself(self) -> None:
        """``page_titled`` heads a section with the page's name: a page
        whose Overview is the thing itself reads "Media", not "Overview"."""
        page = SimpleNamespace(
            single=False, labels={"overview": "Overview"}, folder="none", live=False
        )
        item = SimpleNamespace(title="Media", component=SimpleNamespace(message=""))
        section = templates.env.get_template("pages/overseer/_section.html")

        def heading(**context: object) -> str:
            html = section.render(
                item=item,
                page=page,
                current="overview",
                header_message=None,
                section_partial="components/macros/icons.html",
                **context,
            )
            return text(one(one(html, "header"), "h1"))

        assert heading() == "Overview"
        assert heading(page_titled=True) == "Media"

    def test_figures_are_a_definition_list_the_stat_helper_reads(self) -> None:
        html = render(
            '{{ figures([{"label": "Assets", "value": "$1.00", "negative": False}, {"label": "Owed", "value": "-$2.00", "negative": True}]) }}'
        )
        assert text(select(html, "dl dt")[0]) == "Assets"
        assert "text-error" in select(html, "dd")[1].get("class")


class TestStatsStrip:
    def test_one_strip_with_a_cell_per_term(self) -> None:
        cells = [
            {
                "label": "Income",
                "value": "$10.00",
                "caption": "2 sources",
                "tone": None,
                "attrs": 'hx-get="/x/income"',
            },
            {
                "label": "This month",
                "value": "-$1.00",
                "caption": "short",
                "tone": "error",
                "attrs": "",
            },
        ]
        html = render("{{ stats_strip(cells, id='s') }}", cells=cells)
        strip = one(html, "dl#s")
        assert len(select(strip, "dt")) == 2
        assert one(strip, "[hx-get]").get("hx-get") == "/x/income"
        assert select(strip, "dd")[2].get("data-tone") == "error"


@pytest.mark.parametrize(
    "source",
    [
        '{{ badge("Down", "error") }}',
        '{{ progress(0.5, "error") }}',
        "{{ stats_strip([{'label': 'Owed', 'value': '1', 'tone': 'error'}]) }}",
    ],
)
def test_a_tone_is_coloured_in_one_place(source: str) -> None:
    """Every tone maps to its colour in input.css's ``.toned`` family, so an
    error is the same red on a badge, a bar and a stat."""
    toned = one(render(source), ".toned")
    assert toned.get("data-tone") == "error"
    colours = ("text-aegis-", "text-error")
    assert not [c for c in toned.get("class").split() if c.startswith(colours)]


class TestRankedRows:
    def test_bar_scales_to_the_ratio(self) -> None:
        rows = [
            {
                "label": "Market",
                "count": "2x",
                "value": "$45.00",
                "ratio": 1.0,
                "tone": "teal",
            },
            {
                "label": "Gas",
                "count": "1x",
                "value": "$20.00",
                "ratio": 0.444,
                "tone": "teal",
            },
        ]
        html = render("{{ ranked_rows(rows) }}", rows=rows)
        items = select(html, ".ranked li")
        assert len(items) == 2 and "Market" in text(items[0])
        assert one(items[1], "[style]").get("style") == "width: 44%"


class TestTabsAndChips:
    def test_the_tab_open_is_the_current_one(self) -> None:
        html = render(
            '{% call tab_bar("Views", id="v") %}'
            '{{ tab_item("One", True, "/one") }}{{ tab_item("Two", False, "/two") }}'
            "{% endcall %}"
        )
        links = select(one(html, "nav#v[role=tablist]"), "a")
        assert [(a.get("href"), a.get("aria-current")) for a in links] == [
            ("/one", "page"),
            ("/two", None),
        ]

    @pytest.mark.parametrize(("active", "current"), [(True, "page"), (False, None)])
    def test_a_chip_says_when_it_is_the_one_chosen(
        self, active: bool, current: str | None
    ) -> None:
        chip = render('{{ chip("30d", active, "/x?days=30") }}', active=active)
        assert one(chip, "a").get("aria-current") == current


@pytest.mark.parametrize(
    ("source", "said"),
    [
        (
            '{{ facts([("State", "Up"), ("Note", none), ("Tags", ["a", "b"])]) }}',
            {"State": "Up", "Tags": "a, b"},  # a blank one is left out
        ),
        (
            '{{ stat_row([("p95 ms", "4.2"), ("Clients", 3)]) }}',
            {"p95 ms": "4.2", "Clients": "3"},
        ),
    ],
)
def test_figures_are_pairs_of_a_name_and_its_value(
    source: str, said: dict[str, str]
) -> None:
    assert facts(render(source), "dl") == said


def test_an_avatar_comes_in_sizes() -> None:
    """One mark macro at every size the kit draws a brand at (a footer's
    tiny tile, a table's, a group heading's), never a hand-copied tile."""
    tiny = render('{{ avatar("OpenAI", "/i/openai", size="xs") }}')
    big = render('{{ avatar("Groq", size="lg") }}')
    assert "w-3.5 h-3.5" in one(tiny, "span").get("class")
    assert one(tiny, "img").get("src") == "/i/openai"
    assert "w-7 h-7" in one(big, "[data-avatar]").get("class")
