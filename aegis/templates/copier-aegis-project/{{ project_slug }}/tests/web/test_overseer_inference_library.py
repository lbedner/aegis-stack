"""The Models tab of an engine with a model library: what is on its machine,
each to use or remove, and the models to get, suggested or searched for. The
library itself is ``tests/components/test_inference_library.py``'s."""

from collections.abc import Generator

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.components.inference.library import Failed
from app.components.web_frontend import overseer_inference as page
from app.components.web_frontend import overseer_inference_text as text_page
from app.services.system.models import ComponentStatus, ComponentStatusType
from tests._fake_ollama import ARRIVING, SHELF, serve, shelved
from tests.web.dom import asked, one, select, table_text, text, triggers
from tests.web.overseer import sign_in, status_with

URL = f"/overseer/components/inference/{page.ENGINES[0].engine.id}"
API = "/api/v1/inference/models"


@pytest.fixture
def signed_in(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> Generator[TestClient]:
    healthy = ComponentStatus(
        name="inference", status=ComponentStatusType.HEALTHY, message=""
    )
    sign_in(app, monkeypatch, status_with(healthy))
    with TestClient(app) as client:
        yield client


def _models(client: TestClient, **query: str) -> str:
    answer = client.get(URL, params={"tab": "models"} | query)
    assert answer.status_code == 200
    return answer.text


def _rows(html: str, card: str) -> dict[str, dict[str, str]]:
    return {row["Model"]: row for row in table_text(html, f"#{card} table")}


def _buttons(html: str, model: str) -> list[str]:
    """What the row of ``model``, on this machine, offers: all of it in the
    menu at the row's end, none beside it."""
    row = next(
        r for r in select(html, "#inference-library tbody tr") if model in text(r)
    )
    cells = row.cssselect("td")
    offered = [text(b) for b in cells[-1].cssselect("[role=menu] button")]
    assert len(row.cssselect("button")) == len(offered)
    assert len(row.cssselect("details")) == bool(offered)  # no empty menu
    return offered


def test_the_models_here_are_used_or_removed_but_not_the_one_serving(
    signed_in: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("app.services.ai.models.llm")  # what stores a selection
    shelved(monkeypatch, SHELF)

    html = _models(signed_in)

    assert _buttons(html, "owner/Here-4bit") == ["Use", "Remove"]
    assert _buttons(html, "qwen2.5:7b") == ["Unload"]
    assert "Loaded" in _rows(html, "inference-library")["qwen2.5:7b"]["State"]


def test_the_one_it_falls_back_to_is_not_removed(
    signed_in: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    kept = SHELF.model_copy(update={"needed": ["owner/Here-4bit"]})
    shelved(monkeypatch, kept)
    assert "Remove" not in _buttons(_models(signed_in), "owner/Here-4bit")


def test_a_download_shows_how_far_it_is_and_can_be_cancelled(
    signed_in: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    shelved(monkeypatch, ARRIVING)

    html = _models(signed_in)

    arriving = _rows(html, "inference-library")["owner/Next-4bit"]
    assert arriving["State"] == "Downloading: 953.7 MB of 8.4 GB"
    cancel = [b.get("hx-post") for b in select(html, "#inference-library [hx-post]")]
    assert f"{API}/cancel/owner/Next-4bit" in cancel


async def test_a_download_moves_on_as_its_host_side_says(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Never a reading kept from before: each look is the shelf as it is."""
    shelved(monkeypatch, ARRIVING)
    assert ARRIVING.fetching in [
        s.fetching for s in [await text_page.library_shelf()] if s
    ]
    shelved(monkeypatch, SHELF)
    now = await text_page.library_shelf()
    assert now is not None and now.fetching is None


def test_the_suggested_models_say_whether_they_fit(
    signed_in: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    shelved(monkeypatch, SHELF)

    html = _models(signed_in)
    rows = _rows(html, "inference-offers")
    fits = {name: row["This machine"] for name, row in rows.items()}

    assert (fits["Fits"], fits["Here"]) == ("Fits", "On this machine")
    assert "of memory" in fits["Big"] and "May not fit the disk" in fits["Huge"]
    menus = "#inference-offers td:last-child details [role=menu] [hx-post]"
    offered = {b.get("hx-post") for b in select(html, menus)}
    assert len(select(html, "#inference-offers table details")) == len(offered)
    assert offered == {f"{API}/fetch/owner/{m}-4bit" for m in ("Fits", "Big", "Huge")}


def test_the_models_to_get_are_filtered_and_sorted_in_the_page(
    signed_in: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    shelved(monkeypatch, SHELF)

    html = _models(signed_in, fits="fits")

    form = one(html, "form[data-facets='#inference-offers tbody']")
    ticks = {
        i.get("value"): i.get("checked") is not None
        for i in select(form, "input[name=fits]")
    }
    assert ticks == {"fits": True, "short": False, "here": False}  # as the URL says
    assert [i.get("value") for i in select(form, "input[name=by]")] == ["owner"]
    rows = select(html, "#inference-offers tbody tr[data-facet-by=owner]")
    fits = ["fits", "short", "short", "here"]
    assert [r.get("data-facet-fits") for r in rows] == fits
    for card in ("offers", "library"):
        assert select(html, f"#inference-{card} th button[data-sort-rows]")
        one(html, f"#inference-{card} [data-scroll] table")  # dense, on the canvas
    sizes = select(html, "#inference-offers td[data-sort]")
    assert str(900 * 10**9) in {td.get("data-sort") for td in sizes}


@pytest.fixture
def logos(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, tuple[str, ...]]]:
    """The AI catalog's logos, one for every lab; what was asked of it."""
    surface = pytest.importorskip("app.components.web_frontend.chat_surface")
    if not surface.PERSISTED:
        pytest.skip("no catalog without a database")
    asked: list[dict[str, tuple[str, ...]]] = []

    async def marks(names: dict[str, tuple[str, ...]]) -> dict[str, str]:
        asked.append(names)
        return {key: f"/mark/{key}" for key in names}

    monkeypatch.setattr(surface, "marks", marks)
    return asked


def test_a_model_shows_its_labs_mark_else_its_initial(
    signed_in: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    logos: list[dict[str, tuple[str, ...]]],
) -> None:
    shelved(monkeypatch, SHELF)
    html = _models(signed_in)

    for card in ("library", "offers"):
        marked = select(html, f"#inference-{card} td:first-child img")
        assert {i.get("src") for i in marked} == {"/mark/maker"}
        assert select(html, f"#inference-{card} td:first-child [data-avatar]")
    # The table is sent again every second: a logo is not read each time.
    _models(signed_in)
    assert logos == [{"maker": ("maker",)}]


def test_the_models_show_without_logos_that_cannot_be_read(
    signed_in: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    logos: list[dict[str, tuple[str, ...]]],
) -> None:
    async def down(names: dict[str, tuple[str, ...]]) -> dict[str, str]:
        raise ConnectionRefusedError

    monkeypatch.setattr("app.components.web_frontend.chat_surface.marks", down)
    shelved(monkeypatch, SHELF)
    html = _models(signed_in)

    assert select(html, "#inference-library td:first-child [data-avatar]")
    assert not select(html, "#inference-library td:first-child img")


def test_each_search_has_its_own_filters(
    signed_in: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A checklist outlives a swap by its id: one shared by two searches
    would filter the second by the first's makers."""
    shelved(monkeypatch, SHELF)
    searches = ("found 1", "found-1", "found 通义", "found")
    pages = [_models(signed_in, q=q) for q in searches]
    ids = {select(page, "#inference-offers details")[0].get("id") for page in pages}
    assert len(ids) == 4


def test_a_search_replaces_the_suggestions(
    signed_in: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    shelved(monkeypatch, SHELF)

    found = _rows(_models(signed_in, q="found"), "inference-offers")
    assert set(found) == {"Found-4bit"}
    row = found["Found-4bit"]
    assert row["By"] == "owner" and "Repository" not in row
    assert (row["Released"], row["Updated"]) == ("Dec 19, 2026", "Dec 20, 2026")


def test_a_search_that_could_not_be_asked_says_so(
    signed_in: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    shelved(monkeypatch, SHELF)
    down = one(_models(signed_in, q="down"), "#inference-offers [role=alert]")
    assert "did not answer" in text(down)


def test_what_could_not_be_done_says_why(
    signed_in: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    failed = Failed(model="owner/Odd", action="fetch", why="no family it serves")
    shelved(monkeypatch, SHELF.model_copy(update={"failed": failed}))

    assert "Could not download owner/Odd: no family it serves" in _models(signed_in)


def test_with_its_host_side_down_it_says_what_to_start(
    signed_in: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    shelved(monkeypatch, None)

    html = _models(signed_in)

    assert "host side is not running" in html
    assert not select(html, "#inference-offers")


def test_an_engine_without_a_library_keeps_its_table(
    signed_in: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    serve(monkeypatch)
    html = _models(signed_in)
    assert select(html, "#inference-models")
    assert not select(html, "#inference-library") + select(html, "#inference-offers")


def test_removing_asks_first(
    signed_in: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = shelved(monkeypatch, SHELF)

    opener = one(_models(signed_in), "#inference-library [hx-get*=confirm]")
    title, button = asked(signed_in, opener)

    assert sent == [] and "owner/Here-4bit" in title
    assert button.get("hx-post") == f"{API}/remove/owner/Here-4bit"


def test_using_one_selects_it_and_says_a_refusal(
    signed_in: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("app.services.ai.models.llm")
    from app.services.ai import service as ai

    selection = f"{text_page.PARTIALS}{text_page.SELECTION_PATH}"
    serve(monkeypatch)
    refused = signed_in.post(selection, data={"model": "owner/Here-4bit"})
    assert refused.status_code == 404  # an engine that loads by name

    selected: list[str] = []

    async def use(model_id: str, force: bool = False) -> object:
        selected.append(model_id)
        return type("Set", (), {"success": False, "message": "needs a newer Splash"})

    monkeypatch.setattr(ai, "set_active_model", use)
    shelved(monkeypatch, SHELF)
    said = signed_in.post(selection, data={"model": "owner/Here-4bit"})

    assert selected == ["owner/Here-4bit"]
    assert "needs a newer Splash" in str(triggers(said))
