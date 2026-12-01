"""The vector store takes vectors and never embeds, tells a missing
collection from a broken one (only ``NotFoundError`` means it is not
there), and refuses one another model embedded: its neighbours would be
wrong, so that surfaces, not an empty result.
"""

import asyncio
from datetime import datetime
from pathlib import Path
from typing import Any

from chromadb.errors import NotFoundError
import pytest

from app.services.rag import embedders, replacing
from app.services.rag.embedders import EMBEDDER, Embedder
from app.services.rag.models import Document, Embedded, IndexedFile
from app.services.rag.vectorstore import (
    EmbedderChangedError,
    VectorStoreError,
    VectorStoreManager,
)

OLLAMA = Embedder.of(embedders.OLLAMA, None, "http://ollama:11434")


class _Client:
    def __init__(self, error: Exception) -> None:
        self.error = error

    def get_collection(self, **_: Any) -> Any:
        raise self.error


async def _no_embedding() -> Any:
    """A model whose vector for a text is its length: what was embedded,
    by whom, without one."""
    return lambda texts, question=False: [[float(len(t)), 1.0] for t in texts]


def _manager(
    tmp_path: Path, client: Any, embedder: Embedder | None = None
) -> VectorStoreManager:
    manager = VectorStoreManager(persist_directory=str(tmp_path), embedder=embedder)
    manager._client = client
    manager._embedding = _no_embedding  # type: ignore[method-assign]
    return manager


@pytest.mark.asyncio
async def test_a_missing_collection_is_an_empty_result(tmp_path: Path) -> None:
    missing = NotFoundError("Collection docs does not exist.")
    manager = _manager(tmp_path, _Client(missing))
    assert await manager.search("q", "docs") == []
    assert await manager.get_collection_info("docs") is None
    assert await manager.remove_by_source("docs", ["a.md"]) == 0


@pytest.mark.asyncio
async def test_a_broken_collection_surfaces(tmp_path: Path) -> None:
    manager = _manager(tmp_path, _Client(ValueError("the index is corrupt")))
    with pytest.raises(ValueError, match="corrupt"):
        await manager.search("q", "docs")
    with pytest.raises(ValueError, match="corrupt"):
        await manager.get_collection_info("docs")


class _Collection:
    """A collection that keeps what it was given."""

    metadata: dict[str, Any] = {}
    configuration_json: dict[str, Any] = {}

    def __init__(self, metadatas: list[dict[str, Any]] | None = None) -> None:
        self.upserted: list[dict[str, Any]] = []
        self.metadatas = metadatas or []
        self.queried: list[dict[str, Any]] = []

    def query(self, **asked: Any) -> dict[str, Any]:
        self.queried.append(asked)
        return {"documents": [["alpha"]], "metadatas": [[{}]], "distances": [[0.2]]}

    def upsert(self, **batch: Any) -> None:
        self.upserted.append(batch)

    def count(self) -> int:
        return len(self.metadatas)

    def get(self, **_: Any) -> dict[str, Any]:
        return {"ids": [], "metadatas": self.metadatas}


class _Holding:
    def __init__(self, collection: _Collection) -> None:
        self.collection = collection

    def get_or_create_collection(self, **_: Any) -> _Collection:
        return self.collection

    def get_collection(self, name: str = "", **_: Any) -> _Collection:
        if name.endswith(replacing.ASIDE):  # none was left set aside
            raise NotFoundError(name)
        return self.collection


@pytest.mark.asyncio
async def test_each_chunk_says_when_it_was_indexed(tmp_path: Path) -> None:
    """What the index holds and since when is the index's own: the
    knowledge base's records are read from it."""
    collection = _Collection()
    chunk = Document(content="a", metadata={"source": "a.md", "chunk_index": 0})

    await _manager(tmp_path, _Holding(collection)).add_documents([chunk], "docs")

    (batch,) = collection.upserted
    assert datetime.fromisoformat(batch["metadatas"][0]["indexed_at"])


@pytest.mark.asyncio
async def test_a_file_lists_when_it_was_indexed_and_what_it_is(tmp_path: Path) -> None:
    earlier, later = "2026-10-26T10:00:00", "2026-10-27T10:00:00"
    collection = _Collection(
        [
            {"source": "a.md", "file_type": "documentation", "indexed_at": earlier},
            {"source": "a.md", "file_type": "documentation", "indexed_at": later},
            {"source": "b.py"},  # indexed before chunks said when
        ]
    )

    files = await _manager(tmp_path, _Holding(collection)).list_indexed_files("docs")

    assert files == [
        IndexedFile(
            source="a.md",
            chunks=2,
            indexed_at=datetime.fromisoformat(later),
            content_type="documentation",
        ),
        IndexedFile(source="b.py", chunks=1),
    ]


@pytest.mark.asyncio
async def test_embedding_and_storing_are_apart(tmp_path: Path) -> None:
    """One process embeds (a worker), another stores (the one writer): the
    vectors travel between them as plain JSON, and the store takes them as
    they are, embedding nothing itself."""
    collection = _Collection()
    store = _manager(tmp_path, _Holding(collection))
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


@pytest.mark.asyncio
async def test_the_model_is_told_a_question_from_what_is_kept(tmp_path: Path) -> None:
    """A model with task prefixes leads each with its own (``embedders``)."""
    store = _manager(tmp_path, _Holding(_Collection()))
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


class _Opened:
    """A client that says how each collection was opened: with a model
    (search) or without one, and which it created."""

    def __init__(self, held: set[str]) -> None:
        self.held = held
        self.opened: list[tuple[str, bool]] = []
        self.created: list[str] = []
        self.made: dict[str, dict[str, Any]] = {}

    def get_collection(self, name: str, **given: Any) -> _Collection:
        self.opened.append((name, "embedding_function" in given))
        if name not in self.held:
            raise NotFoundError(f"Collection {name} does not exist.")
        return _Collection([{"source": "a.md"}])

    def create_collection(self, name: str, **given: Any) -> _Collection:
        self.created.append(name)
        self.made[name] = given
        return _Collection()


@pytest.mark.asyncio
async def test_only_what_embeds_loads_the_model(tmp_path: Path) -> None:
    """Counting, listing, removing and storing vectors embedded already
    open a collection without the model, so a page that only reads never
    waits for it; a new collection records who embeds by name alone, and
    is handed no embedding function: the store never embeds."""
    client = _Opened({"docs"})
    manager = _manager(tmp_path, client)
    loaded: list[bool] = []

    async def model() -> Any:
        loaded.append(True)
        return await _no_embedding()

    manager._embedding = model  # type: ignore[method-assign]
    vectors = Embedded(
        ids=["a"],
        texts=["a"],
        metadatas=[{"source": "a"}],
        vectors=[[1.0]],
        embedder=manager.embedder.name,
    )

    await manager.get_collection_info("docs")
    await manager.list_indexed_files("docs")
    await manager.remove_by_source("docs", ["a.md"])
    await manager.store(vectors, "docs")
    assert loaded == [] and not any(with_model for _, with_model in client.opened)

    await manager.store(vectors, "new")
    assert client.created == ["new"] and loaded == []
    assert client.made["new"]["embedding_function"] is None
    assert client.made["new"]["metadata"][EMBEDDER] == manager.embedder.name


@pytest.mark.asyncio
async def test_the_model_loads_once_off_the_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Loading takes seconds: in a thread, so the server keeps answering,
    and once however many ask for it at the same time."""
    import threading

    from app.services.rag import vectorstore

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


class _Shrunk:
    """A collection holding a file's three chunks, deleting what it is told."""

    def __init__(self) -> None:
        self.deleted: list[str] = []

    def get(self, **_: Any) -> dict[str, Any]:
        return {"ids": ["a:0", "a:1", "a:2"]}

    def delete(self, ids: list[str]) -> None:
        self.deleted += ids


@pytest.mark.asyncio
async def test_a_file_read_again_loses_only_the_chunks_it_no_longer_makes(
    tmp_path: Path,
) -> None:
    """Its new chunks are stored over the old ones (the same ids); only those
    past its new end go, not every chunk deleted and written back."""
    collection = _Shrunk()

    gone = await _manager(tmp_path, _Holding(collection)).remove_by_source(  # type: ignore[arg-type]
        "docs", ["a.md"], keep={"a:0", "a:1"}
    )

    assert collection.deleted == ["a:2"] and gone == 1


@pytest.mark.asyncio
async def test_a_question_is_embedded_here_and_asked_as_a_vector(
    tmp_path: Path,
) -> None:
    """Chroma is handed the question's vector, never its text: who embeds
    is no business of the store's."""
    collection = _Collection()
    manager = _manager(tmp_path, _Holding(collection))
    (found,) = await manager.search("four", "docs", dedupe=False)
    (asked,) = collection.queried
    assert asked["query_embeddings"] == [[4.0, 1.0]] and "query_texts" not in asked
    assert found.content == "alpha" and found.score == pytest.approx(0.8)


def _made_by(recorded: dict[str, Any], chroma: dict[str, Any] | None = None) -> Any:
    collection = _Collection([{"source": "a.md"}])
    collection.metadata = recorded
    collection.configuration_json = {"embedding_function": chroma} if chroma else {}
    return collection


BGE = "sentence-transformers:BAAI/bge-small-en-v1.5"
# What Chroma recorded of a collection made before ours was.
BY_CHROMA = {
    "type": "known",
    "name": "sentence_transformer",
    "config": {"model_name": "BAAI/bge-small-en-v1.5"},
}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "collection",
    [_made_by({EMBEDDER: BGE}), _made_by({}, BY_CHROMA)],
    ids=["recorded", "recorded by Chroma, before"],
)
async def test_a_collection_another_model_embedded_is_refused(
    tmp_path: Path, collection: Any
) -> None:
    """Its neighbours would be wrong, so it says to reindex: on a search,
    and on storing more into it. Its counts still read, marked stale."""
    manager = _manager(tmp_path, _Holding(collection), OLLAMA)
    vectors = Embedded(
        ids=["a"], texts=["a"], metadatas=[{}], vectors=[[1.0]], embedder=OLLAMA.name
    )
    with pytest.raises(EmbedderChangedError, match="Reindex docs"):
        await manager.search("q", "docs")
    with pytest.raises(EmbedderChangedError, match=BGE):
        await manager.store(vectors, "docs")
    assert collection.queried == [] and collection.upserted == []
    info = await manager.get_collection_info("docs")
    assert info and info.embedder == BGE and info.stale


@pytest.mark.asyncio
async def test_a_collection_its_own_model_embedded_is_searched(
    tmp_path: Path,
) -> None:
    collection = _made_by({EMBEDDER: OLLAMA.name})
    manager = _manager(tmp_path, _Holding(collection), OLLAMA)
    assert await manager.search("q", "docs")
    info = await manager.get_collection_info("docs")
    assert info and info.embedder == OLLAMA.name and not info.stale
    await manager.check("docs")
    # One the same model embedded bare, before it was sent its task
    # prefixes, is read again: a prefixed question would not match it.
    held = _Holding(_made_by({EMBEDDER: "ollama:nomic-embed-text"}))
    bare = _manager(tmp_path, held, OLLAMA)
    was = await bare.get_collection_info("docs")
    assert was and was.stale
    # One that says nothing of who embedded it is taken as it is.
    assert await _manager(tmp_path, _Holding(_made_by({})), OLLAMA).search("q", "docs")


@pytest.mark.asyncio
async def test_a_collection_set_aside_comes_back_or_goes(tmp_path: Path) -> None:
    """Embedding a collection again starts from nothing with the old one
    kept beside it (real Chroma: a rename), until the new one is in."""
    manager = VectorStoreManager(persist_directory=str(tmp_path), embedder=OLLAMA)
    old = Embedded(
        ids=["a"],
        texts=["old"],
        metadatas=[{"source": "a"}],
        vectors=[[1.0, 0.0]],
        embedder=OLLAMA.name,
    )
    new = Embedded(
        ids=["a", "b"],
        texts=["n", "m"],
        metadatas=[{"source": "a"}] * 2,
        vectors=[[1.0, 0.0, 0.0]] * 2,
        embedder=OLLAMA.name,
    )

    await manager.store(old, "docs")
    await replacing.aside(manager, "docs")
    assert await manager.list_collections() == []  # set aside is not another
    await manager.store(new, "docs")  # another size of vector: a new collection
    await replacing.settle(manager, "docs", replaced=False)
    assert await manager.list_collections() == ["docs"]
    assert (await manager.get_collection_info("docs")).count == 1  # type: ignore[union-attr]

    await replacing.aside(manager, "docs")
    await manager.store(new, "docs")
    await replacing.settle(manager, "docs", replaced=True)
    assert (await manager.get_collection_info("docs")).count == 2  # type: ignore[union-attr]

    # The process died after setting it aside: it comes back.
    await replacing.aside(manager, "docs")
    await manager.check("docs")
    assert (await manager.get_collection_info("docs")).count == 2  # type: ignore[union-attr]
    # It died with a new one half made: the one set aside goes, and the
    # collection can be set aside again.
    await replacing.aside(manager, "docs")
    await manager.store(old, "docs")
    await manager.check("docs")
    await replacing.aside(manager, "docs")
