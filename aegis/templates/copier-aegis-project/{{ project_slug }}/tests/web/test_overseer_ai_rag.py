"""The Overseer AI page's RAG sections: how the index is set up and what it
holds (Knowledge: each collection, its files in the drawer, a new one made
with parts of the app ticked, known by their code (the twin's map, no path
typed), and files uploaded; a source removed, all re-indexed, the
collection deleted), and asking it a question (Search: ranked chunks with
score and source). Read through the RAG service, so present whenever RAG
is, database or not."""

from datetime import datetime
from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

pytest.importorskip("app.services.rag", reason="no RAG in this stack")

from app.components.web_frontend import overseer_ai_rag  # noqa: E402
from app.components.web_frontend.overseer_live import JOB_DONE, JOB_EVENT  # noqa: E402
from app.core.cache import CacheService, get_cache  # noqa: E402
from app.core.time import today  # noqa: E402
from app.services.rag import knowable, sources  # noqa: E402
from app.services.rag.knowable import Knowable  # noqa: E402
from app.services.rag.models import (  # noqa: E402
    CollectionInfo,
    FileIndexResult,
    IndexedFile,
)
from app.services.rag.uploads import PATTERN  # noqa: E402
from app.services.rag.vectorstore import EmbedderChangedError  # noqa: E402
from app.services.system.jobs import JobSnapshot  # noqa: E402
from tests._jobs import followed, held_job
from tests.services.rag.fakes import FakeIndex, index_fixture  # noqa: E402, F401
from tests.web.dom import (
    checked,
    figures,
    location,
    one,
    select,
    table_rows,
    text,
    triggers,
)
from tests.web.overseer import AI, page_html, sign_in, status_with  # noqa: E402

# What the twin offers, and each pick's files of a type (a folder, to the
# fake index): what ``rag.knowable`` hands the form, and reads for a pick.
KNOWABLE = Knowable(
    parts=[
        ("Services", [("service:ai", "ai", "AI")]),
        ("Docs", [("docs", "docs", "The documentation")]),
    ],
    types=[("Code", [".py"]), ("Docs", [".md"])],
    held={"service:ai": {".py": (188, 984_064)}, "docs": {".md": (12, 40_960)}},
    ticked=[".py"],
)
CODE = {"service:ai": "/code/app/services/ai", "docs": "/code/docs", "x": "/gone"}


def _read(
    picked: list[str], extensions: list[str], exclude: list[str] | None = None
) -> list[str]:
    assert extensions, "a pick is read for the types ticked"
    return [CODE[p] for p in picked]


PAGE = "/overseer/services/ai"
PARTIALS = "/partials/overseer/ai"
STATUS: dict[str, Any] = {
    "enabled": True,
    "persist_directory": "./data/chromadb",
    "embedding_provider": "sentence-transformers",
    "embedding_model": "all-MiniLM-L6-v2",
    "chunk_size": 1000,
    "chunk_overlap": 200,
    "default_top_k": 5,
    "last_activity": None,
}


def _records(
    monkeypatch: pytest.MonkeyPatch, name: str, answer: Any = None
) -> list[tuple[Any, ...]]:
    """The page's own ``name`` recorded, not run: each call's arguments,
    answered with ``answer`` (raised, when it is an error)."""
    asked: list[tuple[Any, ...]] = []

    async def record(*given: Any, **named: Any) -> Any:
        asked.append((*given, *named.values()))
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(overseer_ai_rag, name, record)
    return asked


COLLECTIONS = [
    CollectionInfo(name="docs", count=120, doc_count=8),
    CollectionInfo(name="code", count=900, doc_count=40),
]


@pytest.fixture
def client(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    _records(monkeypatch, "collection_stats", COLLECTIONS)
    _records(monkeypatch, "collection_names", ["docs", "code"])
    _records(monkeypatch, "collection_files", [])
    _records(monkeypatch, "service_status", (STATUS, []))
    monkeypatch.setattr(knowable, "knowable", lambda: KNOWABLE)
    monkeypatch.setattr(knowable, "paths_of", _read)
    sign_in(app, monkeypatch, status_with(services=[AI]))
    kept = CacheService()  # each test's own: a listing kept is not the next's
    app.dependency_overrides[get_cache] = lambda: kept
    return TestClient(app)


def _steps(html: Any) -> list[str]:
    """A wizard's steps, in order, by title."""
    steps = select(html, "[data-wizard-steps] li")
    return [text(one(step, "[data-step-title]")) for step in steps]


def _get(client: TestClient, section: str, query: str = "") -> str:
    return page_html(client, PAGE, section, query)


def test_knowledge_shows_the_index_and_its_collections(client: TestClient) -> None:
    html = _get(client, "knowledge")
    rows = [text(r) for r in select(html, "#ai-collections tbody tr")]
    assert "docs" in rows[0] and "120" in rows[0] and "8" in rows[0]
    assert "all-MiniLM-L6-v2" in text(one(html, "#ai-rag-setup"))
    shown = figures(html, "#ai-rag-figures")
    assert shown["Collections"] == "2" and shown["Chunks"] == "1,020"


CODE_URL = "/overseer/code?file=docs%2Fintro.md"


@pytest.fixture
def intro(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> str:
    """The drawer of ``docs``, holding one file whose source opens in Code."""
    file = IndexedFile(
        source="/srv/docs/intro.md",
        chunks=12,
        indexed_at=datetime(today().year, 10, 1, 9),  # another year's would say which
        content_type="markdown",
    )
    _records(monkeypatch, "collection_files", [file])
    monkeypatch.setattr(overseer_ai_rag, "file_url", lambda path: CODE_URL)
    return client.get(f"{PARTIALS}/collections/docs/drawer").text


def test_a_collection_opens_with_its_files(client: TestClient, intro: str) -> None:
    """Each by its name, under the folder every file shares, said once, with
    its type, chunks and when it was indexed."""
    link = one(select(_get(client, "knowledge"), "#ai-collections tbody tr")[0], "a")
    assert "collection=docs" in link.get("href")
    assert "/srv/docs" in text(one(intro, "#ai-collection-files [data-under]"))
    row = one(intro, "#ai-collection-files [data-file]")
    assert [text(cell) for cell in select(row, "[data-cell]")] == [
        "intro.md",
        "markdown",
        "12",
        "Oct 1",
    ]
    assert one(row, "[data-file-type]").get("data-file-type") == "markdown"


def test_a_file_is_opened_read_again_or_removed_from_its_menu(intro: str) -> None:
    menu = one(intro, "#ai-collection-files details[data-dropdown]")
    assert (text(one(menu, "a")), one(menu, "a").get("href")) == (
        "Open in Code",
        CODE_URL,
    )
    again = one(menu, "[hx-post*='/reindex']")
    remove = one(menu, "[hx-get*='/sources/remove']")
    assert text(again) == "Re-index"
    for url in (again.get("hx-post"), remove.get("hx-get")):
        assert "source=%2Fsrv%2Fdocs%2Fintro.md" in url


def test_a_collection_takes_more_sources_and_keeps_the_rest_behind_its_menu(
    client: TestClient, intro: str
) -> None:
    actions = one(intro, "#ai-collection-actions")
    assert [text(b) for b in select(actions, ":scope > button")] == ["Add sources"]
    more = one(actions, "details[data-dropdown]")
    assert text(one(more, "[hx-post$='/collections/docs/reindex']")) == "Re-index"
    assert text(one(more, "[hx-get*='confirm-delete']")) == "Delete collection"
    # Adding opens the steps in the dialog, for this collection: no Name.
    add = one(actions, "[hx-get$='/collections/docs/add']")
    adding = client.get(add.get("hx-get")).text
    assert one(adding, "input[name=collection]").get("value") == "docs"
    assert _steps(adding) == ["Source code", "File types", "Files", "Review"]


def test_a_collections_files_are_under_their_folders() -> None:
    """Built from the paths recorded (not the disk, which may be another
    machine's), the folder they all share dropped: a folder's own files,
    then its folders by name, each with what is anywhere under it."""

    def row(path: str, chunks: int) -> dict[str, Any]:
        return {"source": {"path": path, "url": None}, "chunks": chunks}

    tree = overseer_ai_rag.foldered(
        [
            row("/app/docs/b/deep/z.md", 4),
            row("/app/docs/readme.md", 1),
            row("/app/docs/a/x.md", 2),
            row("/app/docs/b/y.md", 3),
        ]
    )
    assert (tree["under"], tree["files"]) == ("/app/docs", 4)
    assert tree["label"] == "4 files, 10 chunks"
    assert [r["source"]["path"] for r in tree["rows"]] == ["readme.md"]
    a, b = tree["folders"]
    assert (a["name"], a["label"]) == ("a", "1 file, 2 chunks")
    assert (b["name"], b["label"]) == ("b", "2 files, 7 chunks")
    assert [r["source"]["path"] for r in b["rows"]] == ["y.md"]
    assert [f["name"] for f in b["folders"]] == ["deep"]
    # An uploaded file has no folder, and shares none with one that has.
    mixed = overseer_ai_rag.foldered([row("notes.txt", 1), row("/srv/a.md", 1)])
    assert mixed["under"] == ""
    assert [r["source"]["path"] for r in mixed["rows"]] == ["notes.txt"]
    assert [f["name"] for f in mixed["folders"]] == ["srv"]
    # By name in any case; two recorded under one name are both there.
    cased = overseer_ai_rag.foldered(
        [row("/d/b.md", 1), row("/d/A.md", 1), row("//d/b.md", 1), row("/d/Z/q", 1)]
    )
    [d] = cased["folders"]
    assert [r["source"]["path"] for r in d["rows"]] == ["A.md", "b.md", "b.md"]
    assert [f["path"] for f in d["folders"]] == ["/d/Z"]
    assert overseer_ai_rag.foldered([])["files"] == 0


def _files(count: int, listings: list[str] | None = None) -> Any:
    """A collection of ``count`` files in three folders, each listing of
    it noted in ``listings``."""

    async def files(name: str) -> list[IndexedFile]:
        if listings is not None:
            listings.append(name)
        return [
            IndexedFile(
                source=f"/app/{n % 3}/f{n}.py",
                chunks=1,
                indexed_at=datetime(2026, 10, 1, 9),
                content_type="python",
            )
            for n in range(count)
        ]

    return files


def test_a_big_collection_opens_with_its_folders_shut(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A few files are all shown; hundreds would bury the drawer."""

    def drawer(count: int) -> str:
        monkeypatch.setattr(overseer_ai_rag, "collection_files", _files(count))
        return client.get(f"{PARTIALS}/collections/docs/drawer").text

    def folders(html: str) -> list[Any]:
        return select(html, "#ai-collection-files details[data-folder]")

    small = drawer(6)
    few = folders(small)
    assert [text(one(f, "[data-folder-name]")) for f in few] == ["0", "1", "2"]
    assert all(f.get("open") is not None for f in few)
    # One opened or shut stays so when the drawer is sent again.
    assert few[0].get("data-fold") == "knowledge:docs:/0"
    # A small one arrives whole: every row, nothing left to fetch.
    assert len(select(small, "[data-file]")) == 6
    assert select(small, "#ai-collection-files [hx-trigger^=intersect]") == []

    count = overseer_ai_rag.OPEN + 1
    big = drawer(count)
    shut = folders(big)
    assert not any(f.get("open") is not None for f in shut)
    # A big one sends its folders' lines only: a folder's rows are read
    # when it first opens (once: shut and opened again, they are there).
    assert select(big, "[data-file]") == []
    [first, *_] = [one(f, "[hx-get]") for f in shut]
    url = f"{PARTIALS}/collections/docs/folder?path=/0"
    assert (first.get("hx-get"), first.get("hx-trigger")) == (url, "intersect once")
    rows = select(client.get(url).text, "[data-file]")
    assert len(rows) == len(range(0, count, 3))
    assert text(select(rows[0], "[data-cell]")[0]) == "f0.py"
    gone = client.get(f"{PARTIALS}/collections/docs/folder?path=/nope")
    assert gone.status_code == 404


def test_a_big_collections_folders_share_one_listing(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Opening the drawer lists the collection; each folder opened after
    reads that listing, until the drawer is sent again."""
    listings: list[str] = []
    files = _files(overseer_ai_rag.OPEN + 1, listings)
    monkeypatch.setattr(overseer_ai_rag, "collection_files", files)

    folder = f"{PARTIALS}/collections/docs/folder"

    client.get(f"{PARTIALS}/collections/docs/drawer")
    for path in ("/0", "/1", "/2"):
        assert client.get(folder, params={"path": path}).status_code == 200
    assert listings == ["docs"]

    client.get(f"{PARTIALS}/collections/docs/drawer")
    assert listings == ["docs", "docs"]


def test_a_collection_that_is_not_there_is_a_404(client: TestClient) -> None:
    """A drawer for a name the index does not hold (a stale link): no such
    collection, not a crash."""
    assert client.get(f"{PARTIALS}/collections/gone/drawer").status_code == 404


def test_a_collection_is_deleted(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    deleted = _records(monkeypatch, "delete_collection", True)
    button = one(
        client.get(f"{PARTIALS}/collections/docs/confirm-delete").text,
        "button[hx-delete]",
    )
    assert button.get("data-api-done") == "Collection deleted"  # whole, unquoted
    assert client.delete(f"{PARTIALS}/collections/docs").status_code == 204
    assert deleted == [("docs",)]

    # Not while it is being indexed: its next batch would make it again.
    running = SimpleNamespace(status="running", label="Indexing 1 of 9 files...")
    monkeypatch.setattr(sources, "last_job", lambda name: running)
    busy = client.delete(f"{PARTIALS}/collections/docs")
    assert busy.status_code == 409 and "being indexed" in busy.json()["detail"]
    assert deleted == [("docs",)]


@pytest.fixture
def form(client: TestClient) -> Any:
    """The dialog that makes a knowledge base."""
    one(_get(client, "knowledge"), "[hx-get$='/collections/new']")
    return one(client.get(f"{PARTIALS}/collections/new").text, "form")


def test_a_knowledge_base_is_made_a_step_at_a_time(form: Any) -> None:
    assert form.get("hx-post") == f"{PARTIALS}/sources"
    assert _steps(form) == ["Name", "Source code", "File types", "Files", "Review"]
    steps = select(form, "[data-wizard-step]")
    # Only the first shows until it is passed.
    assert [s.get("x-cloak") is not None for s in steps] == [False] + [True] * 4
    # Enter in a step walks on, as Next does, never submitting early.
    assert one(form, "[data-wizard]").get("@keydown.enter") == "enter($event)"
    # What the index takes as a name, said under it once typed otherwise.
    named = one(steps[0], "input[name=collection]")
    assert named.get("required") is not None
    assert named.get("pattern") == PATTERN  # the server's own rule
    assert "no spaces" in text(one(steps[0], "[data-invalid]"))
    assert text(one(form, "[data-wizard-submit] button")) == "Make knowledge base"


def test_the_parts_and_types_to_read_come_ticked(form: Any) -> None:
    """Every part of the app from the start, and the types the loader takes
    for its own; each kind flipped at once."""
    _, code, kinds, files, review = select(form, "[data-wizard-step]")
    assert [text(g) for g in select(code, "p.caps")] == ["Services", "Docs"]
    assert checked(code, "input[name=part]") == ["service:ai", "docs"]
    assert len(select(code, "[data-all-parts]")) == len(KNOWABLE.parts)
    # Whose code, and from where: never a doubt which folder that is.
    root = text(one(code, "[data-root]"))
    assert KNOWABLE.app in root and KNOWABLE.root in root
    types = [i.get("value") for i in select(kinds, "[data-file-types] input")]
    assert types == [".py", ".md"]
    assert checked(kinds, "[data-file-types] input") == [".py"]
    assert select(kinds, "[data-all-types]")
    # Files of a type the loader reads.
    picker = one(files, "[data-file-picker] input[type=file]")
    assert picker.get("accept") == ",".join(KNOWABLE.readable)
    assert select(review, "[data-review]") and select(review, "[data-total]")


def test_what_was_picked_is_indexed_in_the_background(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The dialog closes, the collection opens."""
    started = _records(monkeypatch, "start_adding", "job-1")
    uploads = [("refunds.md", b"14 days"), ("returns.md", b"x")]

    response = client.post(
        f"{PARTIALS}/sources",
        data={"collection": "policies", "part": "service:ai", "extension": ".py"},
        files=[("file", upload) for upload in uploads],
    )

    assert started == [("policies", uploads, ["service:ai"], [".py"])]
    assert "collection=policies" in location(response)
    assert triggers(response)["toast"]["text"] == "Indexing policies..."


@pytest.mark.parametrize(
    ("worker", "provider", "slow"),
    [
        (False, "sentence-transformers", True),
        (True, "sentence-transformers", False),
        (False, "openai", False),
    ],
)
def test_the_review_says_when_indexing_will_be_slow(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    worker: bool,
    provider: str,
    slow: bool,
) -> None:
    """Embedding on this server's CPU, with no worker to spread it over:
    what would make it faster, said before it starts."""
    from app.services.rag import embedding

    monkeypatch.setattr(embedding, "workers", lambda: worker)
    config = SimpleNamespace(chunk_size=1000, embedding_provider=provider)
    monkeypatch.setattr(
        overseer_ai_rag, "_service", lambda: SimpleNamespace(config=config)
    )

    form = one(client.get(f"{PARTIALS}/collections/new").text, "form")

    review = select(form, "[data-wizard-step]")[-1]
    assert bool(select(review, "[data-slow]")) is slow


def test_a_picker_left_empty_sends_no_upload(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It still sends its field, as an empty string."""
    started = _records(monkeypatch, "start_adding", "job-1")

    client.post(
        f"{PARTIALS}/sources",
        data={"collection": "docs", "part": ["service:ai", "docs"], "extension": ".md"},
        files={"file": ("", b"", "application/octet-stream")},
    )

    assert started == [("docs", [], ["service:ai", "docs"], [".md"])]


def test_what_cannot_be_added_is_said_at_once(
    client: TestClient, index: FakeIndex, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A refusal is the error toast, before any job; the index failing too."""
    nothing = client.post(f"{PARTIALS}/sources", data={"collection": "docs"})

    broken = RuntimeError("Collection code does not exist.")
    _records(monkeypatch, "start_adding", broken)
    failing = client.post(f"{PARTIALS}/sources", data={"collection": "code"})

    assert triggers(nothing)["toast"]["tone"] == "error"
    toast = triggers(failing)["toast"]
    assert toast["tone"] == "error" and "does not exist" in toast["text"]


def test_a_running_job_is_followed_on_the_drawer(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pushed as it changes (SSE), nothing polled; a collection still being
    made, not yet in the index, opens too."""
    job = JobSnapshot(
        job_id="j1",
        name="rag-sources:fresh",
        status="running",
        label="Indexing 50 of 200 files...",
        result=None,
        error=None,
    )

    def last_job(collection: str) -> JobSnapshot:
        return job

    monkeypatch.setattr(overseer_ai_rag, "last_job", last_job)

    html = client.get(f"{PARTIALS}/collections/fresh/drawer").text

    stream = one(html, "#ai-collection-job [sse-connect]")
    assert stream.get("sse-connect").endswith("/collections/fresh/jobs/j1/events")
    assert stream.get("sse-close") == JOB_DONE
    assert one(stream, "progress").get("value") == "0.25"
    assert not select(html, "[hx-trigger*='every']")  # never polled


def test_how_a_job_ended_is_said() -> None:
    def ended(status: str, **left: Any) -> dict[str, Any]:
        job = {"job_id": "j", "status": status, "label": ""}
        return job | {"result": None, "error": None} | left

    some = overseer_ai_rag.job_view(
        "docs", ended("done", result={"files": 2, "chunks": 9, "unread": ["a.bin"]})
    )
    broke = overseer_ai_rag.job_view("docs", ended("failed", error="Unreadable"))

    clean = overseer_ai_rag.job_view(
        "docs", ended("done", result={"files": 1200, "chunks": 4728, "unread": []})
    )
    running = overseer_ai_rag.job_view("docs", ended("running", label="Reading"))

    # Its card says where it stands: going, done, or failed.
    assert (running["title"], clean["title"], broke["title"]) == (
        "Indexing",
        "Done",
        "Failed",
    )
    assert clean["label"] == "1,200 files, 4,728 chunks."
    assert some["tone"] == "warn"
    assert "2 files" in some["label"] and "a.bin" in some["label"]
    assert broke["tone"] == "error" and broke["label"] == "Unreadable"


async def test_the_job_is_pushed_until_it_ends() -> None:
    """Each change pushed, then the end: the stream closed, the drawer
    loaded once more so its files are the new ones."""
    result = {"files": 2, "chunks": 4, "unread": []}
    job_id, go = held_job("rag-sources:docs", "Indexing 1 of 2 files...", result)

    frames = await followed(overseer_ai_rag.job_events("docs", job_id), go)

    assert frames[0].startswith(f"event: {JOB_EVENT}")
    assert any("2 files" in f for f in frames)
    assert "/collections/docs/drawer" in frames[-2]
    assert frames[-1].startswith(f"event: {JOB_DONE}")


def test_a_source_is_removed(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    gone = FileIndexResult(
        file_path="/srv/docs/a.md", file_hash="h", chunk_count=3, action="removed"
    )
    removed = _records(monkeypatch, "remove_source", gone)
    confirm = client.get(
        f"{PARTIALS}/collections/docs/sources/remove",
        params={"source": "/srv/docs/a.md"},
    ).text
    assert "source=%2Fsrv%2Fdocs%2Fa.md" in one(confirm, "button[hx-delete]").get(
        "hx-delete"
    )

    response = client.delete(
        f"{PARTIALS}/collections/docs/sources", params={"source": "/srv/docs/a.md"}
    )

    assert response.status_code == 204
    assert removed == [("docs", "/srv/docs/a.md")]


def test_a_collection_is_read_again(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """In the background too: its drawer follows it."""
    started = _records(monkeypatch, "start_reindex", "job-2")

    response = client.post(f"{PARTIALS}/collections/docs/reindex")
    one_file = client.post(
        f"{PARTIALS}/collections/docs/reindex", params={"source": "/srv/a.md"}
    )

    assert started == [("docs", None), ("docs", "/srv/a.md")]
    assert "collection=docs" in location(response)
    assert "collection=docs" in location(one_file)


def test_search_offers_each_collection(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """By name alone: counting each collection's files reads every chunk."""

    counted = _records(monkeypatch, "collection_stats", COLLECTIONS)
    options = [
        o.get("value")
        for o in select(
            _get(client, "search"), "#ai-rag-search select[name=collection] option"
        )
    ]
    assert options == ["docs", "code"] and counted == []


@pytest.mark.parametrize(
    ("query", "why"),
    [
        # Another model embedded it: not searched until it is re-indexed.
        ("tools", str(EmbedderChangedError("code", "one-model", "another"))),
        (" ", None),
    ],
    ids=["another embedder", "no question"],
)
def test_a_search_that_cannot_be_made_is_the_error_toast(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, query: str, why: str | None
) -> None:
    refused = EmbedderChangedError("code", "one-model", "another")
    asked = _records(monkeypatch, "search", refused)
    response = client.post(
        f"{PARTIALS}/rag/search", data={"collection": "code", "query": query}
    )

    toast = triggers(response)["toast"]
    assert toast["tone"] == "error" and (why is None or toast["text"] == why)
    assert bool(asked) is (why is not None)


def test_a_search_returns_ranked_chunks(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = SimpleNamespace(
        rank=1,
        score=0.91,
        content="Aegis is a stack.",
        metadata={"source": "docs/intro.md"},
        matched=["Aegis"],
    )
    asked = _records(monkeypatch, "search", [found])
    monkeypatch.setattr(overseer_ai_rag, "file_url", lambda path: CODE_URL)
    response = client.post(
        f"{PARTIALS}/rag/search",
        data={"collection": "docs", "query": "what is aegis", "top_k": "3"},
    )
    assert response.status_code == 200, response.text
    assert [set(given) for given in asked] == [{"what is aegis", "docs", 3}]
    result = text(one(response.text, "#ai-rag-results"))
    assert (
        "Aegis is a stack." in result and "docs/intro.md" in result and "0.91" in result
    )
    # Its source as the drawer shows it: its type's icon, opening in Code.
    [row] = table_rows(response.text, "#ai-rag-results table")
    assert one(row["Source"], "a").get("href") == CODE_URL
    assert one(row["Source"], "[data-file-type]").get("data-file-type") == "markdown"
    # The names the question spelled out that it holds: why it is first.
    assert text(row["Holds"]) == "Aegis"
    # Its text under it, as source in a code block (its lines kept), open
    # from the start: not a cell beside the path, squeezing it.
    detail = one(response.text, "#ai-rag-results tr[data-detail] .code-block")
    assert "Aegis is a stack." in text(detail)
    assert "Text" not in row


def test_a_collection_says_who_embedded_it_and_when_that_changed(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each collection names the model that embedded it; one another
    model embedded is marked, with what to do; and an embedder that is
    not there to ask is a problem the page says."""

    stale = CollectionInfo(
        name="code",
        count=1,
        embedder="sentence-transformers:BAAI/bge-small-en-v1.5",
        stale=True,
    )
    fresh = CollectionInfo(name="docs", count=1, embedder="ollama:nomic-embed-text")
    down = ["http://ollama:11434 did not answer: ConnectError"]
    _records(monkeypatch, "collection_stats", [fresh, stale])
    _records(monkeypatch, "service_status", (STATUS, down))

    page = _get(client, "knowledge")

    docs, code = select(one(page, "#ai-collections"), "tbody tr")
    assert "ollama:nomic-embed-text" in text(docs) and "Re-index" not in text(docs)
    assert "bge-small" in text(code) and "Re-index to search" in text(code)
    one(code, "[data-tone='warn']")
    assert "did not answer" in text(one(page, "#ai-rag-problems"))
