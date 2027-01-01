"""``render()``: one route, two render paths.

A page template ends with ``{% extends layout %}``; the helper sets
``layout`` to the page layout for a full load and to the bare fragment when
htmx asks, so no view ever needs two URLs or two templates. And what a page
is built from beside it: links that keep a list's filters, chips, rows.
"""

from collections.abc import Callable
from typing import Any

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
import pytest
from starlette.responses import Response

from app.components.web_frontend.rendering import (
    chart,
    chips,
    form_number,
    hx_replace,
    ranked,
    render,
    status_cell,
    with_query,
)
from tests.web.conftest import HX
from tests.web.dom import one

PROBE_PAGE = (
    "{% extends layout %}"
    '{% block app_content %}<p id="probe">{{ word }}</p>{% endblock %}'
)


@pytest.fixture
def app(add_template: Callable[[str, str], None]) -> FastAPI:
    add_template("pages/_probe.html", PROBE_PAGE)
    tiny = FastAPI()

    @tiny.get("/probe")
    def probe(request: Request) -> Response:
        return render(request, "pages/_probe.html", {"word": "hi"})

    @tiny.get("/probe-422")
    def probe_422(request: Request) -> Response:
        return render(request, "pages/_probe.html", {"word": "bad"}, status_code=422)

    return tiny


class TestRender:
    def test_full_load_renders_inside_the_page_layout(self, client: TestClient) -> None:
        page = client.get("/probe").text
        one(page, "head title")
        one(page, "main#app-content #probe")

    def test_htmx_request_renders_the_bare_fragment(self, hx: TestClient) -> None:
        """Nothing but the block: it is swapped into ``#app-content``, so a
        second sidebar or main would nest inside the live page."""
        assert hx.get("/probe").text.strip() == '<p id="probe">hi</p>'

    def test_boosted_request_is_a_full_load(self, client: TestClient) -> None:
        """``hx-boost`` swaps the whole body, so it needs the full page."""
        page = client.get("/probe", headers=HX | {"HX-Boosted": "true"}).text
        one(page, "head title")

    def test_status_code_passes_through(self, hx: TestClient) -> None:
        """Validation re-renders (pattern 1) return the form with a 422."""
        response = hx.get("/probe-422")
        assert response.status_code == 422
        one(response.text, "#probe")

    def test_response_varies_on_the_htmx_header(self, client: TestClient) -> None:
        """Same URL, two bodies: caches must key on the header or a full
        load could be served a fragment."""
        assert "HX-Request" in client.get("/probe").headers["vary"]


def test_ranked_rows_scale_to_the_largest() -> None:
    rows = ranked([{"label": "a", "n": 4}, {"label": "b", "n": 1}], by="n")
    assert [r["ratio"] for r in rows] == [1.0, 0.25]
    assert ranked([{"label": "none", "n": 0}], by="n")[0]["ratio"] == 0


def test_chart_data_is_one_labelled_series() -> None:
    assert chart(["Mon"], "Spend", [1.5], money=True) == {
        "labels": ["Mon"],
        "series": [{"label": "Spend", "values": [1.5]}],
        "format": "money",
    }
    assert "format" not in chart(["Mon"], "Calls", [3])


@pytest.mark.parametrize("oob", ["", "#list"])
def test_a_link_replaces_its_own_part_of_the_page(oob: str) -> None:
    url = "/items?x=1&page=2"
    a = one(f"<a {hx_replace(url, '#items', oob=oob)}>n</a>", "a")
    assert a.get("hx-get") == url
    assert a.get("hx-target") == a.get("hx-select") == "#items"
    assert (a.get("hx-swap"), a.get("hx-push-url")) == ("outerHTML", "true")
    assert (a.get("hx-select-oob") or "") == oob
    assert "&amp;" in str(hx_replace(url, "#items"))


@pytest.mark.parametrize(
    ("query", "url"),
    [
        ({"q": "haiku", "usable": None}, "/p?q=haiku"),
        ({"q": ""}, "/p"),
        ({"vendor": ["openai", "meta"]}, "/p?vendor=openai&vendor=meta"),
    ],
)
def test_a_link_keeps_the_filters_that_are_set(query: dict[str, Any], url: str) -> None:
    assert with_query("/p", **query) == url


def test_each_chip_sets_its_choice_and_keeps_the_rest() -> None:
    """None takes the filter off; a multi-select keeps every value."""
    choices = [(None, "All"), ("ai", "ai")]
    assert chips("/p", "action", choices, "ai", kind=["a", "b"]) == [
        {"label": "All", "url": "/p?kind=a&kind=b", "active": False},
        {"label": "ai", "url": "/p?kind=a&kind=b&action=ai", "active": True},
    ]


def test_a_status_may_carry_a_second_line() -> None:
    assert status_cell("Done", "ok") == {"label": "Done", "tone": "ok"}
    assert status_cell("Running", "accent", "Edit a.py")["sub"] == "Edit a.py"


@pytest.mark.parametrize(
    ("typed", "kind", "number"), [("", int, None), (" 5 ", int, 5), ("0.3", float, 0.3)]
)
def test_an_optional_number_is_blank_or_a_number(
    typed: str, kind: type, number: float | None
) -> None:
    assert form_number(typed, "Priority", kind) == number


def test_what_is_not_a_number_names_its_field() -> None:
    with pytest.raises(ValueError, match="Priority must be a whole number"):
        form_number("high", "Priority")
