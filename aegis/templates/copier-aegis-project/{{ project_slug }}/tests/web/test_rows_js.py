"""How rows.js exports and sorts a table's rows (static/js/rows.js, run
in node): CSV quoted as spreadsheets read it, a cell a spreadsheet would
run as a formula made text, a Markdown table that stays one, numbers
sorted as numbers."""

import json
from pathlib import Path

from app.core.untrusted import FORMULA, defused
from tests.web.node import EVENTS, call, run

ROWS_JS = Path("app/components/web_frontend/static/js/rows.js")
# The server's rule, as the page hands it to rows.js (``data-formula``).
RULE = f"new RegExp({json.dumps(FORMULA.pattern)})"


def test_a_cell_is_defused_in_the_page_as_on_the_server() -> None:
    """One rule read in two languages: a sign or an operator first is a
    formula unless the cell is a number, "+inf" and "-nan" included."""
    cells = [
        "=1+1",
        "+inf",
        "-nan",
        "-1_000",
        "@SUM(A1)",
        "\tx",
        "-5",
        "-1,234",
        "+3.5",
        "-.5",
        "a=b",
    ]
    assert call(ROWS_JS, f"{cells}.map((v) => c.defused(v, {RULE}))") == [
        defused(cell) for cell in cells
    ]
    assert [defused(cell) != cell for cell in cells] == [True] * 6 + [False] * 5


def test_rows_js_reads_formula_once_from_its_script_tag() -> None:
    """When loaded in a page, rows.js reads ``data-formula`` from
    ``document.currentScript`` so callers of ``defused``/``toCsv``/``toTsv``
    need not pass the rule."""
    script = f"""
global.document = {{
  currentScript: {{ dataset: {{ formula: {json.dumps(FORMULA.pattern)} }} }},
  addEventListener() {{}},
}};
const c = require(ROWS_JS);
console.log(JSON.stringify([
  c.defused('=1+1'),
  c.defused('-1,234'),
  c.toCsv(['a', 'b'], [['=1+1', '-1,234']]),
  c.toTsv(['a', 'b'], [['=1+1', '-1,234']]),
]));
"""
    assert run(script, ROWS_JS=ROWS_JS) == [
        "'=1+1",
        "-1,234",
        'a,b\r\n\'=1+1,"-1,234"',
        "a\tb\n'=1+1\t-1,234",
    ]


def test_csv_quotes_what_needs_it_and_defuses_formulas() -> None:
    rows = [["a,b", 'say "hi"', "=1+1", "-5", "line\nbreak"]]
    assert call(ROWS_JS, f"c.toCsv(['x', 'y', 'z', 'n', 'l'], {rows}, {RULE})") == (
        'x,y,z,n,l\r\n"a,b","say ""hi""",\'=1+1,-5,"line\nbreak"'
    )


def test_markdown_escapes_its_pipes_and_keeps_a_row_a_line() -> None:
    rows = [["a|b", "two\nlines"]]
    assert call(ROWS_JS, f"c.toMarkdown(['x', 'y'], {rows})") == (
        "| x | y |\n| --- | --- |\n| a\\|b | two lines |"
    )


def test_numbers_sort_as_numbers_and_text_as_text() -> None:
    values = ["10", "9", "-2", "1.5", "b", "A"]
    assert call(ROWS_JS, f"{values}.sort(c.compare)") == [
        "-2",
        "1.5",
        "9",
        "10",
        "A",
        "b",
    ]


def test_json_keeps_two_columns_of_one_name() -> None:
    """A join's ``u.id, o.id``: an object keeps one key, so the second is
    named apart."""
    assert call(ROWS_JS, "c.toJson(['id', 'id', 'name'], [['1', '2', 'x']])") == (
        '[\n  {\n    "id": "1",\n    "id_2": "2",\n    "name": "x"\n  }\n]'
    )


def test_a_sorted_row_keeps_its_keys_line_under_it() -> None:
    """The line of where a row's keys lead moves with its row."""
    script = """
const c = require(ROWS_JS);
const row = (v) => ({ dataset: {}, cells: [{ textContent: v, dataset: {} }], v });
const links = (v) => ({ dataset: { links: "" }, cells: [], v });
const order = [];
const body = { children: [row('10'), links('10 keys'), row('9'), row('-2')], append: (...rows) => order.push(...rows.map((r) => r.v)) };
c.sortBody(body, 0, false);
console.log(JSON.stringify(order));
"""
    assert run(script, ROWS_JS=ROWS_JS) == ["-2", "9", "10", "10 keys"]


# A ``data_table`` of one sorted column, "Size", as rows.js sees it.
TABLE = (
    EVENTS
    + """
global.document = { addEventListener: on, querySelectorAll: () => tables };
const table = (shown, first) => {
  const attrs = {};
  const body = { children: shown.map(([text, sort]) => (
    { dataset: {}, cells: [{ textContent: text, dataset: sort === undefined ? {} : { sort } }] })),
    append(...rows) { this.children = rows; } };
  const it = { matches: () => true, closest: () => ({ id: 'offers' }), tBodies: [body] };
  const th = { cellIndex: 0, textContent: ' Size ', closest: () => it,
    getAttribute: (k) => attrs[k] ?? null, setAttribute: (k, v) => { attrs[k] = v; },
    removeAttribute: (k) => { delete attrs[k]; } };
  th.parentElement = { cells: [th] };
  it.tHead = { rows: [th.parentElement] };
  const button = { dataset: { sortRows: first }, closest: () => th };
  it.press = () => fire('click', { target: { closest: (sel) => (sel === '[data-sort-rows]' ? button : null) } });
  it.shown = () => body.children.map((tr) => tr.cells[0].textContent);
  return it;
};
let tables = [];
require(ROWS_JS);
"""
)


def test_a_column_sorts_by_what_it_holds_not_how_it_reads() -> None:
    """9.8 GB is under 10.2 GB and 900 MB under both; the largest is first
    where the column says so, and a blank is last either way."""
    script = """
const sizes = table([['9.8 GB', '9800'], ['-', ''], ['900 MB', '900'], ['10.2 GB', '10200']], 'descending');
sizes.press(); const once = sizes.shown();
sizes.press(); console.log(JSON.stringify([once, sizes.shown()]));
"""
    assert run(TABLE + script, ROWS_JS=ROWS_JS) == [
        ["10.2 GB", "9.8 GB", "900 MB", "-"],
        ["900 MB", "9.8 GB", "10.2 GB", "-"],
    ]


def test_a_table_sent_again_keeps_the_order_picked() -> None:
    """A download's progress, or another search, redraws the table."""
    script = """
table([['b'], ['a']], '').press();
const again = table([['c'], ['a'], ['b']], '');
tables = [again];
fire('htmx:load', {});
console.log(JSON.stringify(again.shown()));
"""
    assert run(TABLE + script, ROWS_JS=ROWS_JS) == ["a", "b", "c"]
