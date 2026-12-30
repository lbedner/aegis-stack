"""``data_table``: the one table macro in the app.

Columns are declared, rows are objects or dicts, and formatting goes
through the filters, so a page never hand-writes a ``<table>``.
"""

from dataclasses import dataclass
from datetime import date

from app.components.web_frontend.assets import STATIC_DIR
from app.components.web_frontend.file_icons import icon_for
from app.components.web_frontend.rendering import templates
from tests.web.dom import none, one, select, text

COLUMNS = [
    {"key": "when", "label": "Date", "kind": "date"},
    {"key": "name", "label": "Name"},
    {"key": "amount", "label": "Amount", "kind": "money", "align": "right"},
]


@dataclass
class Row:
    when: date
    name: str
    amount: int
    currency: str = "USD"


def render(columns: list[dict], rows: list, **kwargs: object) -> str:
    template = templates.env.from_string(
        '{% from "components/macros/table.html" import data_table %}'
        "{{ data_table(columns, rows, **kwargs) }}"
    )
    return template.render(columns=columns, rows=rows, kwargs=kwargs)


class TestDataTable:
    def test_a_column_may_render_its_own_header(self) -> None:
        template = templates.env.from_string(
            '{% from "components/macros/table.html" import data_table %}'
            '{% macro box() %}<input type="checkbox" data-all>{% endmacro %}'
            '{{ data_table([{"key": "name", "label": "Name", "header": box}], rows) }}'
        )
        html = template.render(rows=[{"name": "Coffee"}])
        assert select(html, "thead th input[data-all]")

    def test_a_plain_table_has_labelled_headings_and_cells_by_kind(self) -> None:
        html = render(COLUMNS, [Row(date(2026, 7, 15), "Coffee", -450)])
        assert [text(th) for th in select(html, "thead th")] == [
            "Date",
            "Name",
            "Amount",
        ]

        cells = [text(td) for td in select(html, "tbody td")]
        assert cells[0].startswith("Jul 15")
        assert cells[1] == "Coffee"
        assert cells[2] == "-$4.50"

        assert "text-right" in (select(html, "thead th")[2].get("class") or "")
        assert "text-right" in (select(html, "tbody td")[2].get("class") or "")

        none(html, "th button")
        none(html, "table[data-keeps-sort]")

        none(html, "tr[data-detail]")
        none(html, "button[aria-expanded]")

    def test_a_column_that_sorts_has_a_button_and_its_cells_their_value(self) -> None:
        """``sort`` names the field holding what the cell shows, where the
        text would sort wrong; a number or a date is its own."""
        html = render(
            [
                {"key": "name", "label": "Name", "sort": True},
                {
                    "key": "size",
                    "label": "Size",
                    "sort": "bytes",
                    "first": "descending",
                },
                {"key": "uses", "label": "Uses", "kind": "int", "sort": True},
                {"key": "about", "label": "About"},
            ],
            [{"name": "a", "size": "1 KB", "bytes": 1024, "uses": 1200}],
        )
        heads = [text(b) for b in select(html, "th button[data-sort-rows]")]
        assert heads == ["Name", "Size", "Uses"]
        size = one(html, "th:nth-child(2) button")
        assert size.get("data-sort-rows") == "descending"
        cells = [td.get("data-sort") for td in select(html, "tbody td")]
        assert cells == [None, "1024", "1200", None]
        one(html, "table[data-keeps-sort]")

    def test_a_dense_table_is_flat_on_the_canvas_under_its_header(self) -> None:
        """As Logs and Voice > Models are: tight rows scrolling under a
        header that stays, no card to bleed out of."""
        html = render(COLUMNS, [Row(date(2026, 7, 15), "Coffee", -450)], dense=True)
        scroller = one(html, "[data-scroll]")
        assert "-mx-5" not in (scroller.get("class") or "").split()
        assert "sticky" in (one(html, "thead").get("class") or "").split()
        cell = select(html, "td")[0]
        assert {"px-3", "py-1"} <= set((cell.get("class") or "").split())

    def test_a_blank_cell_of_a_sorted_column_says_it_is_blank(self) -> None:
        """Drawn as a dash, it would sort as one: first, not last."""
        columns = [{"key": "released", "label": "Released", "sort": True}]
        rows = [{"released": None}, {"released": "-"}, {"released": "2026-12-19"}]
        cells = select(render(columns, rows), "td")
        assert [c.get("data-sort") for c in cells] == ["", "", None]

    def test_a_row_says_what_the_filters_over_it_match(self) -> None:
        html = render(
            [{"key": "name", "label": "Name"}], [{"name": "a", "facets": {"by": "me"}}]
        )
        one(html, 'tr[data-facet-by="me"]')

    def test_money_honours_the_row_currency(self) -> None:
        html = render(COLUMNS, [Row(date(2026, 7, 15), "Tea", 250, currency="GBP")])
        assert text(select(html, "tbody td")[2]) == "£2.50"

    def test_accepts_dict_rows(self) -> None:
        html = render(
            [{"key": "name", "label": "Name"}], [{"name": "Rent"}, {"name": "Gas"}]
        )
        assert [text(td) for td in select(html, "tbody td")] == ["Rent", "Gas"]

    def test_empty_rows_render_the_empty_state_instead_of_a_table(self) -> None:
        html = render(COLUMNS, [], empty="No transactions yet")
        none(html, "table")
        assert text(one(html, "h2")) == "No transactions yet"

    def test_empty_has_a_default_title(self) -> None:
        html = render(COLUMNS, [])
        assert text(one(html, "h2")) == "Nothing here yet"

    def test_blank_values_render_as_a_dash(self) -> None:
        html = render([{"key": "name", "label": "Name"}], [{"name": None}])
        assert text(one(html, "tbody td")) == "-"


class TestRowsAndActions:
    def test_row_id_names_each_row(self) -> None:
        html = render(COLUMNS, [{"id": 1, "name": "a", "amount": 100}], row_id="txn")
        one(html, "tr#txn-1")

    def test_a_call_block_adds_an_actions_column(self) -> None:
        template = templates.env.from_string(
            '{% from "components/macros/table.html" import data_table %}'
            '{% call(row) data_table(columns, rows, row_id="r") %}'
            '<button data-for="{{ row.id }}">x</button>{% endcall %}'
        )
        html = template.render(
            columns=COLUMNS, rows=[{"id": 7, "name": "a", "amount": 1}]
        )
        assert len(select(html, "thead th")) == len(COLUMNS) + 1
        assert one(html, "tr#r-7 td:last-child button").get("data-for") == "7"

    def test_table_row_can_answer_out_of_band(self) -> None:
        template = templates.env.from_string(
            '{% from "components/macros/table.html" import table_row %}'
            '{{ table_row(columns, row, id="r-1", oob=True) }}'
        )
        html = template.render(columns=COLUMNS, row={"id": 1, "name": "a", "amount": 1})
        assert one(html, "tr#r-1").get("hx-swap-oob") == "outerHTML"


class TestCellKinds:
    def test_status_renders_a_badge(self) -> None:
        columns = [{"key": "state", "label": "State", "kind": "status"}]
        html = render(columns, [{"state": {"label": "Overdue", "tone": "warn"}}])
        badge = one(html, "td [data-tone]")
        assert text(badge) == "Overdue" and badge.get("data-tone") == "warn"

    def test_a_status_may_say_more_under_its_badge(self) -> None:
        """As a link does (``sub``): a job's step under where it stands."""
        columns = [{"key": "state", "label": "State", "kind": "status"}]
        state = {"label": "Running", "tone": "accent", "sub": "Edit app/main.py"}
        cell = one(render(columns, [{"state": state}]), "tbody td")
        assert text(one(cell, "[data-tone]")) == "Running"
        assert text(cell) == "Running Edit app/main.py"

    def test_signed_money_carries_a_plus_and_a_tone(self) -> None:
        columns = [
            {"key": "amount", "label": "Amount", "kind": "money", "signed": True}
        ]
        html = render(columns, [{"amount": 250}, {"amount": -250}])
        cells = select(html, "tbody td")
        assert text(cells[0]) == "+$2.50" and "text-aegis-teal" in cells[0].get("class")
        assert text(cells[1]) == "-$2.50" and "text-error" in cells[1].get("class")

    def test_code_is_monospace(self) -> None:
        columns = [{"key": "key", "label": "Key", "kind": "code"}]
        assert text(one(render(columns, [{"key": "cache:user:1"}]), "td code")) == (
            "cache:user:1"
        )

    def test_code_wraps_anywhere_so_the_table_fits(self) -> None:
        """A path has no spaces: it breaks mid-word rather than push the
        columns after it out of view on a narrow screen."""
        columns = [{"key": "key", "label": "Key", "kind": "code"}]
        code = one(render(columns, [{"key": "/code/app/cli/ai/chat.py"}]), "td code")
        assert "[overflow-wrap:anywhere]" in code.get("class")

    def test_a_marked_links_second_line_stays_under_its_label(self) -> None:
        """Beside the mark with the label, not back under the mark."""
        columns = [{"key": "name", "label": "Name", "kind": "link", "mark": True}]
        row = {"name": {"label": "Fix it", "sub": "agent"}, "icon_url": "/claude.svg"}
        cell = one(render(columns, [row]), "tbody td")

        (beside,) = cell.getchildren()
        mark, words = beside.getchildren()
        assert one(mark, "img").get("src") == "/claude.svg"
        assert text(words) == "Fix itagent"
        assert text(one(words, "[data-sub]")) == "agent"

    def test_a_file_is_drawn_by_its_type(self) -> None:
        """As VS Code's Material Icon Theme draws it, by the theme's own map:
        a whole name first, then the longest extension, else a plain file."""
        columns = [{"key": "file", "label": "File", "kind": "file"}]
        paths = ["a.py", "README.md", "app.js", "x.css", "Dockerfile", "notes.zzz"]
        html = render(columns, [{"file": {"path": p}} for p in paths])
        icons = select(html, "img[data-file-type]")
        assert [i.get("data-file-type") for i in icons] == [
            "python",
            "readme",
            "javascript",
            "css",
            "docker",
            "file",
        ]
        # Each a file served with the app: the theme's icons are vendored.
        for icon in icons:
            assert (STATIC_DIR / icon.get("src").removeprefix("/static/")).is_file()

    def test_a_file_with_a_light_variant_renders_both_theme_icons(self) -> None:
        """File types with a light variant render both dark and light images,
        switched by CSS on ``[data-theme$="-light"]``; others render one."""
        assert icon_for("a.py").light_url is None
        assert icon_for("pyproject.toml").kind == "python-misc"
        assert icon_for("pyproject.toml").light_url is None
        jinja_icon = icon_for("template.jinja")
        assert jinja_icon.kind == "jinja"
        assert jinja_icon.url == "/static/vendor/file-icons/jinja.svg"
        assert jinja_icon.light_url == "/static/vendor/file-icons/jinja_light.svg"
        assert icon_for("sconstruct").light_url == "/static/vendor/file-icons/scons_light.svg"

        columns = [{"key": "file", "label": "File", "kind": "file"}]
        html = render(
            columns,
            [{"file": {"path": "a.py"}}, {"file": {"path": "template.jinja"}}],
        )
        assert [i.get("data-file-type") for i in select(html, "img[data-file-type]")] == [
            "python",
            "jinja",
        ]
        dark = one(html, 'img[data-file-icon="dark"]')
        light = one(html, 'img[data-file-icon="light"]')
        assert dark.get("src") == "/static/vendor/file-icons/jinja.svg"
        assert light.get("src") == "/static/vendor/file-icons/jinja_light.svg"
        for img in (dark, light):
            assert (STATIC_DIR / img.get("src").removeprefix("/static/")).is_file()

        css = (STATIC_DIR / "css/app.css").read_text()
        assert '[data-theme$="-light"] [data-file-icon="dark"]' in css
        assert '[data-file-icon="light"]' in css

    def test_a_link_opens_its_item_in_the_target(self) -> None:
        columns = [
            {"key": "title", "label": "Title", "kind": "link", "target": "#main"}
        ]
        link = one(
            render(columns, [{"title": {"label": "Lease", "url": "/d?id=1"}}]), "td a"
        )
        assert text(link) == "Lease" and link.get("href") == "/d?id=1"
        assert link.get("hx-target") == "#main"

    def test_a_wrapping_column_wraps(self) -> None:
        columns = [{"key": "rule", "label": "Rule", "wrap": True}]
        cell = one(render(columns, [{"rule": "Host(`a`) && Path(`/b`)"}]), "tbody td")
        assert "whitespace-normal" in cell.get("class")

    def test_an_avatar_shows_the_brand_mark_before_the_name(self) -> None:
        columns = [{"key": "name", "label": "Provider", "kind": "avatar"}]
        html = render(columns, [{"name": "Anthropic", "icon_url": "/icons/anthropic"}])
        assert one(html, "td img").get("src") == "/icons/anthropic"
        assert text(one(html, "td")) == "Anthropic"

    def test_without_a_mark_the_avatar_is_the_initial(self) -> None:
        columns = [{"key": "name", "label": "Provider", "kind": "avatar"}]
        html = render(columns, [{"name": "groq", "icon_url": None}])
        assert one(html, "td [data-avatar]").get("data-avatar") == "G"
        assert not select(html, "td img")

    def test_toned_money_colours_without_the_plus(self) -> None:
        columns = [
            {"key": "balance", "label": "Balance", "kind": "money", "toned": True}
        ]
        html = render(columns, [{"balance": -100}])
        cell = one(html, "tbody td")
        assert text(cell) == "-$1.00" and "text-error" in cell.get("class")


class TestDetailRows:
    SOURCE = (
        '{% from "components/macros/table.html" import data_table %}'
        '{% macro more(row) %}<p class="more">{{ row.name }} detail</p>{% endmacro %}'
        "{{ data_table(columns, rows, detail=more) }}"
    )

    def _render(self) -> str:
        rows = [
            Row(date(2026, 7, 15), "Coffee", -450),
            Row(date(2026, 7, 16), "Tea", -300),
        ]
        return templates.env.from_string(self.SOURCE).render(columns=COLUMNS, rows=rows)

    def test_each_row_carries_a_hidden_detail_row(self) -> None:
        html = self._render()
        details = select(html, "tr[data-detail]")
        assert [text(one(d, ".more")) for d in details] == [
            "Coffee detail",
            "Tea detail",
        ]
        assert all(d.get("x-show") == "open" for d in details)
        assert one(details[0], "td").get("colspan") == str(len(COLUMNS) + 1)

    def test_a_button_toggles_the_detail(self) -> None:
        html = self._render()
        buttons = select(html, "tbody button[aria-expanded]")
        assert len(buttons) == 2
        assert buttons[0].get("aria-expanded") == "false"

    def test_a_flat_row_among_them_has_nothing_to_unfold(self) -> None:
        """A row of its own beside rows that unfold: no toggle and no
        detail, its cells still under their headings."""
        template = templates.env.from_string(
            '{% from "components/macros/table.html" import data_table %}'
            '{% macro more(row) %}<p class="more">{{ row.name }}</p>{% endmacro %}'
            "{{ data_table(columns, rows, detail=more) }}"
        )
        rows = [{"name": "Coffee"}, {"name": "Tea", "flat": True}]
        html = template.render(columns=[{"key": "name", "label": "Name"}], rows=rows)

        folds, flat = select(html, "tbody")
        one(folds, "tr[data-detail]")
        none(flat, "tr[data-detail]")
        none(flat, "button")
        assert [text(td) for td in one(flat, "tr").getchildren()] == ["", "Tea"]


class TestRenderedCells:
    def test_a_column_macro_renders_the_cell(self) -> None:
        source = (
            '{% from "components/macros/table.html" import data_table %}'
            '{% macro shout(value) %}<b class="shout">{{ value|upper }}</b>{% endmacro %}'
            '{{ data_table([{"key": "name", "label": "Name", "render": shout}], rows) }}'
        )
        html = templates.env.from_string(source).render(rows=[{"name": "tea"}])
        assert text(one(html, "td b.shout")) == "TEA"


class TestActionsArgument:
    """Actions can be passed as a macro, so one table serves viewers with and
    without them instead of being written twice."""

    SOURCE = (
        '{% from "components/macros/table.html" import data_table %}'
        '{% macro verbs(row) %}<button class="verb">{{ row.name }}</button>{% endmacro %}'
        "{{ data_table(columns, rows, actions=verbs if show else none) }}"
    )

    def _render(self, show: bool) -> str:
        rows = [Row(date(2026, 7, 15), "Coffee", -450)]
        return templates.env.from_string(self.SOURCE).render(
            columns=COLUMNS, rows=rows, show=show
        )

    def test_a_macro_adds_the_actions_column(self) -> None:
        assert text(one(self._render(True), "td button.verb")) == "Coffee"

    def test_none_leaves_it_out(self) -> None:
        html = self._render(False)
        none(html, "button.verb")
        assert len(select(html, "thead th")) == len(COLUMNS)


def test_a_group_row_heads_the_rows_it_holds() -> None:
    """A row marked ``group`` reads as a heading (``data-group``) and the
    ``child`` rows under it are indented, so a total and its parts share
    one table and one set of columns."""
    columns = [{"key": "name", "label": "Name"}, {"key": "n", "label": "N"}]
    html = render(
        columns,
        [
            {"name": "Chat", "n": 3, "group": True},
            {"name": "stream", "n": 2, "child": True},
            {"name": "plain", "n": 1, "child": True},
        ],
    )
    rows = select(html, "tbody tr")
    assert rows[0].get("data-group") is not None
    assert all(r.get("data-group") is None for r in rows[1:])
    assert "pl-10" in select(rows[1], "td")[0].get("class")
    assert "pl-10" not in select(rows[0], "td")[0].get("class")


def test_an_avatar_comes_in_sizes() -> None:
    """One mark macro at every size the kit draws a brand at (a footer's
    tiny tile, a table's, a group heading's), never a hand-copied tile."""
    template = templates.env.from_string(
        '{% from "components/macros/layout.html" import avatar %}'
        '{{ avatar("OpenAI", "/i/openai", size="xs") }}|{{ avatar("Groq", size="lg") }}'
    )
    tiny, big = template.render().split("|")
    assert "w-3.5 h-3.5" in one(tiny, "span").get("class")
    assert one(tiny, "img").get("src") == "/i/openai"
    assert "w-7 h-7" in one(big, "[data-avatar]").get("class")
