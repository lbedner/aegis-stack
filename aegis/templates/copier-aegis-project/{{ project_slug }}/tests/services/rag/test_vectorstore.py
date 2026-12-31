"""The vector store takes vectors and never embeds, tells a missing
collection from a broken one (only ``NotFoundError`` means it is not
there), and refuses one another model embedded: its neighbours would be
wrong, so that surfaces, not an empty result.
"""

import asyncio
from datetime import datetime
from pathlib import Path
import threading
from typing import Any

from chromadb.errors import NotFoundError
import pytest

from app.services.rag import embedders, replacing, vectorstore
from app.services.rag.embedders import EMBEDDER, Embedder
from app.services.rag.models import Document, Embedded, IndexedFile
from app.services.rag.vectorstore import (
    EmbedderChangedError,
    VectorStoreError,
    VectorStoreManager,
)
from tests.services.rag.fakes import by_length

OLLAMA = Embedder.of(embedders.OLLAMA, None, "http://ollama:11434")


A = {"source": "a.md"}


class _Collection:
    """A collection holding a chunk per metadata given, keeping what it is
    given and asked. ``recorded``: what it says of itself, ours; ``chroma``:
    what Chroma recorded of who embedded it."""

    def __init__(
        self,
        *metadatas: dict[str, Any],
        recorded: dict[str, Any] | None = None,
        chroma: dict[str, Any] | None = None,
    ) -> None:
        self.metadatas = metadatas
        self.metadata = recorded or {}
        self.configuration_json = {"embedding_function": chroma} if chroma else {}
        self.upserted: list[dict[str, Any]] = []
        self.queried: list[dict[str, Any]] = []
        self.deleted: list[str] = []

    def query(self, **asked: Any) -> dict[str, Any]:
        self.queried.append(asked)
        found = {"ids": "a", "documents": "alpha", "metadatas": {}, "distances": 0.2}
        return {key: [[value]] for key, value in found.items()}

    def upsert(self, **batch: Any) -> None:
        self.upserted.append(batch)

    def count(self) -> int:
        return len(self.metadatas)

    def get(self, where: dict[str, Any] | None = None, **_: Any) -> dict[str, Any]:
        sources = where["source"]["$in"] if where else None
        held = [
            (f"{m['source']}:{n}", m)
            for n, m in enumerate(self.metadatas)
            if sources is None or m["source"] in sources
        ]
        return {"ids": [i for i, _ in held], "metadatas": [m for _, m in held]}

    def delete(self, ids: list[str]) -> None:
        self.deleted += ids


class _Chroma:
    """A client holding ``docs`` where given (or opening nothing:
    ``broken``), saying how each collection was opened (with a model or
    without) and made."""

    def __init__(
        self, docs: _Collection | None = None, broken: Exception | None = None
    ) -> None:
        self.held = {"docs": docs} if docs else {}
        self.broken = broken
        self.opened_with: list[dict[str, Any]] = []
        self.made: dict[str, dict[str, Any]] = {}

    def get_collection(self, name: str, **given: Any) -> _Collection:
        self.opened_with.append(given)
        if self.broken:
            raise self.broken
        if name not in self.held:
            raise NotFoundError(f"Collection {name} does not exist.")
        return self.held[name]

    def create_collection(self, name: str, **given: Any) -> _Collection:
        self.made[name] = given
        self.held[name] = _Collection()
        return self.held[name]


def _manager(
    tmp_path: Path, client: _Chroma, embedder: Embedder | None = None
) -> VectorStoreManager:
    manager = VectorStoreManager(persist_directory=str(tmp_path), embedder=embedder)
    manager._client = client  # type: ignore[assignment]
    manager._embedding = by_length  # type: ignore[method-assign]
    return manager


def _vectors(*ids: str, size: int = 1) -> Embedded:
    """Chunks of ``a.md`` embedded already, each a vector of ``size``."""
    return Embedded(
        ids=list(ids),
        texts=list(ids),
        metadatas=[A] * len(ids),
        vectors=[[1.0] * size] * len(ids),
        embedder=OLLAMA.name,
    )


async def test_a_missing_collection_is_an_empty_result(tmp_path: Path) -> None:
    manager = _manager(tmp_path, _Chroma())
    assert await manager.search("q", "docs") == []
    assert await manager.get_collection_info("docs") is None
    assert await manager.remove_by_source("docs", ["a.md"]) == 0


async def test_a_broken_collection_surfaces(tmp_path: Path) -> None:
    broken = _Chroma(broken=ValueError("the index is corrupt"))
    manager = _manager(tmp_path, broken)
    with pytest.raises(ValueError, match="corrupt"):
        await manager.search("q", "docs")
    with pytest.raises(ValueError, match="corrupt"):
        await manager.get_collection_info("docs")


async def test_each_chunk_says_when_it_was_indexed(tmp_path: Path) -> None:
    """What the index holds and since when is the index's own: the
    knowledge base's records are read from it."""
    collection = _Collection()
    chunk = Document(content="a", metadata={"source": "a.md", "chunk_index": 0})

    await _manager(tmp_path, _Chroma(collection)).add_documents([chunk], "docs")

    (batch,) = collection.upserted
    assert datetime.fromisoformat(batch["metadatas"][0]["indexed_at"])


async def test_a_file_lists_when_it_was_indexed_and_what_it_is(tmp_path: Path) -> None:
    earlier, later = "2026-10-26T10:00:00", "2026-10-27T10:00:00"
    collection = _Collection(
        A | {"file_type": "documentation", "indexed_at": earlier},
        A | {"file_type": "documentation", "indexed_at": later},
        {"source": "b.py"},  # indexed before chunks said when
    )

    files = await _manager(tmp_path, _Chroma(collection)).list_indexed_files("docs")

    assert files == [
        IndexedFile(
            source="a.md",
            chunks=2,
            indexed_at=datetime.fromisoformat(later),
            content_type="documentation",
        ),
        IndexedFile(source="b.py", chunks=1),
    ]


async def test_embedding_and_storing_are_apart(tmp_path: Path) -> None:
    """One process embeds (a worker), another stores (the one writer): the
    vectors travel between them as plain JSON, and the store takes them as
    they are, embedding nothing itself."""
    collection = _Collection()
    store = _manager(tmp_path, _Chroma(collection))
    chunks = [
        Document(content="alpha", metadata={"source": "a.md", "chunk_index": 0}),
        Document(content="be", metadata={"source": "a.md", "chunk_index": 1}),
    ]

    embedded = await store.embed(chunks)
    carried = Embedded.model_validate_json(embedded.model_dump_json())
    stats = await store.store(carried, "docs")

    (batch,) = collection.upserted
    assert batch["embeddings"] == [[5.0, 1.0], [2.0, 1.0]]
    assert batch["documents"] == ["alpha", "be"]
    assert batch["ids"] == stats.chunk_ids and len(set(stats.chunk_ids)) == 2
    assert stats.documents_added == 2

    # The batch says who embedded it: a worker on other settings, or on
    # code from before it said so, is refused, not stored as this one's.
    for other in ("ollama:another", ""):
        with pytest.raises(VectorStoreError, match="Restart the worker"):
            await store.store(carried.model_copy(update={"embedder": other}), "docs")
    assert len(collection.upserted) == 1


async def test_the_model_is_told_a_question_from_what_is_kept(tmp_path: Path) -> None:
    """A model with task prefixes leads each with its own (``embedders``)."""
    store = _manager(tmp_path, _Chroma(_Collection()))
    asked: list[tuple[list[str], bool]] = []

    async def model() -> Any:
        def embed(texts: list[str], question: bool = False) -> list[list[float]]:
            asked.append((texts, question))
            return [[1.0] for _ in texts]

        return embed

    store._embedding = model  # type: ignore[method-assign]
    await store.embed([Document(content="kept", metadata={"source": "a.md"})])
    await store.question("asked")
    assert asked == [(["kept"], False), (["asked"], True)]


async def test_only_what_embeds_loads_the_model(tmp_path: Path) -> None:
    """Counting, listing, removing and storing vectors embedded already
    open a collection without the model, so a page that only reads never
    waits for it; a new collection records who embeds by name alone, and
    is handed no embedding function: the store never embeds."""
    client = _Chroma(_Collection(A))
    manager = _manager(tmp_path, client, OLLAMA)
    loaded: list[bool] = []

    async def model() -> Any:
        loaded.append(True)
        return await by_length()

    manager._embedding = model  # type: ignore[method-assign]

    await manager.get_collection_info("docs")
    await manager.list_indexed_files("docs")
    await manager.remove_by_source("docs", ["a.md"])
    await manager.store(_vectors("a"), "docs")
    await manager.store(_vectors("a"), "new")

    assert loaded == [] and not any(client.opened_with)
    assert list(client.made) == ["new"]
    assert client.made["new"]["embedding_function"] is None
    assert client.made["new"]["metadata"][EMBEDDER] == OLLAMA.name


async def test_the_model_loads_once_off_the_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Loading takes seconds: in a thread, so the server keeps answering,
    and once however many ask for it at the same time."""

    async def no_secret(_name: str) -> None:
        return None

    monkeypatch.setattr(vectorstore.secrets, "get", no_secret)
    manager = VectorStoreManager(persist_directory=str(tmp_path))
    built: list[int] = []

    def build(_key: str | None) -> Any:
        built.append(threading.get_ident())
        return object()

    monkeypatch.setattr(manager, "_create_embedding_function", build)

    first, second = await asyncio.gather(manager._embedding(), manager._embedding())

    assert first is second and len(built) == 1
    assert built[0] != threading.get_ident()


async def test_a_file_read_again_loses_only_the_chunks_it_no_longer_makes(
    tmp_path: Path,
) -> None:
    """Its new chunks are stored over the old ones (the same ids); only those
    past its new end go, not every chunk deleted and written back."""
    collection = _Collection(A, A, A, {"source": "b.md"})

    gone = await _manager(tmp_path, _Chroma(collection)).remove_by_source(
        "docs", ["a.md"], keep={"a.md:0", "a.md:1"}
    )

    assert collection.deleted == ["a.md:2"] and gone == 1


async def test_a_question_is_embedded_here_and_asked_as_a_vector(
    tmp_path: Path,
) -> None:
    """Chroma is handed the question's vector, never its text: who embeds
    is no business of the store's."""
    collection = _Collection()
    manager = _manager(tmp_path, _Chroma(collection))
    (found,) = await manager.search("four", "docs", dedupe=False)
    (asked,) = collection.queried
    assert asked["query_embeddings"] == [[4.0, 1.0]] and "query_texts" not in asked
    assert found.content == "alpha" and found.score == pytest.approx(0.8)


BGE = "sentence-transformers:BAAI/bge-small-en-v1.5"
# What Chroma recorded of a collection made before ours was.
BY_CHROMA = {
    "type": "known",
    "name": "sentence_transformer",
    "config": {"model_name": "BAAI/bge-small-en-v1.5"},
}


@pytest.mark.parametrize(
    "collection",
    [_Collection(A, recorded={EMBEDDER: BGE}), _Collection(A, chroma=BY_CHROMA)],
    ids=["recorded", "recorded by Chroma, before"],
)
async def test_a_collection_another_model_embedded_is_refused(
    tmp_path: Path, collection: _Collection
) -> None:
    """Its neighbours would be wrong, so it says to reindex: on a search,
    and on storing more into it. Its counts still read, marked stale."""
    manager = _manager(tmp_path, _Chroma(collection), OLLAMA)
    with pytest.raises(EmbedderChangedError, match="Reindex docs"):
        await manager.search("q", "docs")
    with pytest.raises(EmbedderChangedError, match=BGE):
        await manager.store(_vectors("a"), "docs")
    assert collection.queried == [] and collection.upserted == []
    info = await manager.get_collection_info("docs")
    assert info and info.embedder == BGE and info.stale


@pytest.mark.parametrize(
    "recorded", [{EMBEDDER: OLLAMA.name}, {}], ids=["its own", "not said by whom"]
)
async def test_a_collection_no_other_model_embedded_is_searched(
    tmp_path: Path, recorded: dict[str, str]
) -> None:
    """One that says nothing of who embedded it is taken as it is."""
    held = _Chroma(_Collection(A, recorded=recorded))
    manager = _manager(tmp_path, held, OLLAMA)

    assert await manager.search("q", "docs")
    await manager.check("docs")
    info = await manager.get_collection_info("docs")
    assert info and info.embedder == recorded.get(EMBEDDER) and not info.stale


async def test_one_embedded_before_the_task_prefixes_is_read_again(
    tmp_path: Path,
) -> None:
    """The same model embedded it bare: a prefixed question would not match."""
    bare = _Collection(A, recorded={EMBEDDER: "ollama:nomic-embed-text"})
    info = await _manager(tmp_path, _Chroma(bare), OLLAMA).get_collection_info("docs")
    assert info and info.stale


@pytest.fixture
async def aside(tmp_path: Path) -> VectorStoreManager:
    """A store (real Chroma) whose ``docs``, one chunk, is set aside while
    it is embedded again."""
    manager = VectorStoreManager(persist_directory=str(tmp_path), embedder=OLLAMA)
    await manager.store(_vectors("old", size=2), "docs")
    await replacing.aside(manager, "docs")
    assert await manager.list_collections() == []  # set aside is not another
    return manager


# Another size of vector, as another model's are: only a new collection takes it.
NEW = _vectors("new", "more", size=3)


@pytest.mark.parametrize(("replaced", "held"), [(True, 2), (False, 1)])
async def test_a_collection_set_aside_goes_or_comes_back(
    aside: VectorStoreManager, replaced: bool, held: int
) -> None:
    await aside.store(NEW, "docs")
    await replacing.settle(aside, "docs", replaced=replaced)

    assert await aside.list_collections() == ["docs"]
    info = await aside.get_collection_info("docs")
    assert info is not None and info.count == held


@pytest.mark.parametrize(
    ("made", "held"), [(None, 1), (NEW, 2)], ids=["nothing made yet", "half made"]
)
async def test_one_left_set_aside_by_a_process_that_died_is_put_right(
    aside: VectorStoreManager, made: Embedded | None, held: int
) -> None:
    """With nothing made in its place it comes back; else it goes. Either
    way the collection can be set aside again."""
    if made:
        await aside.store(made, "docs")

    await aside.check("docs")

    info = await aside.get_collection_info("docs")
    assert info is not None and info.count == held
    await replacing.aside(aside, "docs")
