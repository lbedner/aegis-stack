"""The web test kit itself: the ``hx`` client and the DOM helpers.

Every page test in this package leans on these, so they get their own
tests. A helper that silently matched nothing would make every downstream
assertion pass vacuously.
"""

from types import SimpleNamespace

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
import pytest

from tests.web.dom import location, none, one, oob, select, table_rows, text, triggers

PAGE = """<!DOCTYPE html><html><head><title>t</title></head><body>
<main id="app-content">
  <table class="tbl"><tr><td class="c">a</td><td class="c">b</td></tr></table>
  <p class="msg">  hello <b>world</b> </p>
</main></body></html>"""

FRAGMENT = '<div id="row-1"><span class="amt">12.00</span></div>'


@pytest.mark.parametrize(
    ("markup", "css", "found"),
    [
        (PAGE, "td.c", 2),
        (PAGE, "nav", 0),
        # A document is parsed as one, so its head resolves.
        (PAGE, "head title", 1),
        (FRAGMENT, "#row-1 .amt", 1),
        # A fragment is wrapped in a div to be parsed, never a match itself.
        ('<div id="only"></div>', "div", 1),
        ("<p>x</p>", "div", 0),
    ],
)
def test_select_finds_every_match_and_only_those(
    markup: str, css: str, found: int
) -> None:
    assert len(select(markup, css)) == found


def test_one_is_the_single_match_and_none_is_no_match() -> None:
    """Absence is a real assertion too, and each says what was there."""
    assert one(PAGE, "table").get("class") == "tbl"
    none(PAGE, "nav")
    for css, got in (("nav", 0), ("td.c", 2)):
        with pytest.raises(AssertionError, match=f"expected 1 .* got {got}"):
            one(PAGE, css)
    with pytest.raises(AssertionError, match="expected no 'td.c', found 2"):
        none(PAGE, "td.c")


def test_text_collapses_whitespace_and_descends() -> None:
    assert text(one(PAGE, "p.msg")) == "hello world"


@pytest.fixture
def app() -> FastAPI:
    """Override the real app with one route that echoes the htmx header."""
    tiny = FastAPI()

    @tiny.get("/echo")
    def echo(request: Request) -> dict[str, str | None]:
        return {"hx": request.headers.get("HX-Request")}

    return tiny


@pytest.mark.parametrize(("which", "sent"), [("client", None), ("hx", "true")])
def test_only_the_hx_client_asks_as_htmx_does(
    request: pytest.FixtureRequest, which: str, sent: str | None
) -> None:
    client: TestClient = request.getfixturevalue(which)
    assert client.get("/echo").json() == {"hx": sent}


@pytest.mark.parametrize(
    ("markup", "primary", "siblings"),
    [
        (
            '<tr id="a"><td>x</td></tr><span id="n" hx-swap-oob="true">1</span>',
            ["a"],
            ["n"],
        ),
        ('<tr id="a" hx-swap-oob="outerHTML"><td>x</td></tr>', [], ["a"]),
    ],
)
def test_oob_splits_the_answer_from_its_out_of_band_siblings(
    markup: str, primary: list[str], siblings: list[str]
) -> None:
    found = oob(markup)
    assert [[el.get("id") for el in part] for part in found] == [primary, siblings]


def test_table_rows_are_cells_by_header_and_no_opened_rows() -> None:
    inner = (
        "<table><thead><tr><th>Part</th></tr></thead>"
        "<tbody><tr><td>Milk</td></tr></tbody></table>"
    )
    rows = table_rows(
        '<div id="list"><table><thead><tr><th>Name</th><th>Amount</th></tr></thead>'
        "<tbody><tr><td>Rent</td><td>$1</td></tr>"
        f"<tr data-detail><td>{inner}</td></tr></tbody></table></div>",
        "#list > table",
    )
    assert [{k: text(v) for k, v in row.items()} for row in rows] == [
        {"Name": "Rent", "Amount": "$1"}
    ]


def test_what_a_response_does_is_read_from_its_headers() -> None:
    """Events across htmx's three trigger headers, and where it navigates."""
    response = SimpleNamespace(
        headers={
            "HX-Trigger": '{"toast": {"text": "ok"}}',
            "HX-Trigger-After-Settle": '{"dialog:close": null}',
            "HX-Location": '{"path": "/accounts/3", "target": "#app-content"}',
        }
    )
    assert triggers(response) == {"toast": {"text": "ok"}, "dialog:close": None}
    assert location(response) == "/accounts/3"
