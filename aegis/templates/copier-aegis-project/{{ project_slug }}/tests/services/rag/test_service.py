"""Tests for RAG service core functionality."""

from pathlib import Path
import re
from types import SimpleNamespace
from typing import Any
import zlib

import pytest

from app.services.rag.config import RAGServiceConfig
from app.services.rag.service import LoaderError, RAGService


def _by_words(texts: list[str], question: bool = False) -> list[list[float]]:
    """An embedder with no model: a text's vector counts its words, each
    in the slot its checksum picks, so texts sharing words are near."""
    vectors = []
    for text in texts:
        vector = [0.0] * 64
        for word in re.findall(r"[a-z]+", text.lower()):
            vector[zlib.crc32(word.encode()) % 64] += 1.0
        vectors.append(vector)
    return vectors


@pytest.fixture
def rag_service(tmp_path: Path) -> RAGService:
    """A RAG service with temporary storage, embedding by words: the
    stack may ship no embedding model, and none is downloaded for a test."""
    config = RAGServiceConfig(
        persist_directory=str(tmp_path / "chromadb"),
        chunk_size=500,
        chunk_overlap=100,
        default_top_k=3,
    )
    service = RAGService(config)
    service.vectorstore._create_embedding_function = (  # type: ignore[method-assign]
        lambda key: _by_words
    )
    return service


@pytest.fixture
def sample_codebase(tmp_path: Path) -> Path:
    """Create sample files for testing."""
    code_dir = tmp_path / "code"
    code_dir.mkdir()

    (code_dir / "main.py").write_text("""
def calculate_sum(a: int, b: int) -> int:
    \"\"\"Calculate the sum of two numbers.\"\"\"
    return a + b

def main():
    result = calculate_sum(1, 2)
    print(f"Result: {result}")
""")
    (code_dir / "README.md").write_text("""
# Calculator Project

A simple calculator implementation in Python.

## Features
- Add two numbers
- Print results
""")
    return code_dir


async def test_a_folder_is_loaded_whole_or_by_type(
    rag_service: RAGService, sample_codebase: Path
) -> None:
    every = await rag_service.load_documents(sample_codebase)
    code = await rag_service.load_documents(sample_codebase, extensions=[".py"])

    assert sorted(d.metadata["extension"] for d in every) == [".md", ".py"]
    assert [d.metadata["extension"] for d in code] == [".py"]
    with pytest.raises(LoaderError):
        await rag_service.load_documents("/nonexistent/path")


async def test_a_folder_is_indexed_searched_and_deleted(
    rag_service: RAGService, sample_codebase: Path
) -> None:
    chunks = await rag_service.chunk_documents(
        await rag_service.load_documents(sample_codebase)
    )

    stats = await rag_service.refresh_index(sample_codebase, "code")

    assert (stats.collection_name, stats.documents_added) == ("code", len(chunks))
    assert await rag_service.list_collections() == ["code"]
    held = await rag_service.vectorstore.get_collection_info("code")
    assert held is not None
    assert (held.count, held.doc_count) == (len(chunks), 2)
    best, *_ = await rag_service.search("calculate the sum of numbers", "code", top_k=3)
    assert best.metadata["file_name"] == "main.py"

    assert await rag_service.delete_collection("code")

    assert await rag_service.list_collections() == []


async def test_a_missing_path_keeps_the_index(
    rag_service: RAGService, sample_codebase: Path
) -> None:
    await rag_service.refresh_index(sample_codebase, "code")

    with pytest.raises(LoaderError):
        await rag_service.refresh_index(sample_codebase / "typo", "code")

    results = await rag_service.search("calculate the sum of numbers", "code")
    assert {hit.metadata["file_name"] for hit in results} == {"main.py", "README.md"}


async def test_no_matching_files_reports_the_existing_count(
    rag_service: RAGService, sample_codebase: Path
) -> None:
    original = await rag_service.refresh_index(sample_codebase, "code")

    stats = await rag_service.refresh_index(
        sample_codebase, "code", extensions=[".nope"]
    )

    assert stats.documents_added == 0
    assert stats.total_documents == original.total_documents > 0
    assert await rag_service.list_collections() == ["code"]


async def test_no_matching_files_does_not_create_a_collection(
    rag_service: RAGService, sample_codebase: Path
) -> None:
    stats = await rag_service.refresh_index(
        sample_codebase, "code", extensions=[".nope"]
    )

    assert stats.documents_added == stats.total_documents == 0
    assert await rag_service.list_collections() == []


async def test_a_valid_refresh_replaces_the_previous_files(
    rag_service: RAGService, sample_codebase: Path
) -> None:
    await rag_service.refresh_index(sample_codebase, "code", extensions=[".py"])

    await rag_service.refresh_index(sample_codebase, "code", extensions=[".md"])

    results = await rag_service.search("calculator", "code")
    assert {hit.metadata["file_name"] for hit in results} == {"README.md"}


def test_the_status_is_how_it_is_set_up(rag_service: RAGService) -> None:
    status = rag_service.get_service_status()

    assert (status["enabled"], status["chunk_size"], status["chunk_overlap"]) == (
        True,
        500,
        100,
    )
    assert status["persist_directory"] == rag_service.config.persist_directory
    assert rag_service.validate_service() == []


def test_the_rag_service_is_built_on_first_use(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One per process, built after it has booted, so a chunk size or top-k
    saved in the Overseer applies (the API, chat and Overseer all read it)."""
    from app.core.config import settings
    from app.services.rag.config import get_rag_service

    get_rag_service.cache_clear()
    monkeypatch.setattr(settings, "RAG_CHUNK_SIZE", 1234)
    assert get_rag_service().config.chunk_size == 1234
    get_rag_service.cache_clear()


class _Store:
    """A vector store keeping the order it was asked in."""

    def __init__(self) -> None:
        self.asked: list[str] = []

    async def remove_by_source(self, collection_name: str, sources: list[str]) -> int:
        self.asked.append(f"remove {sources[0]}")
        return 0

    async def add_documents(self, documents: list[Any], collection_name: str) -> Any:
        self.asked.append(f"add {len(documents)}")
        return SimpleNamespace(chunk_ids=[])

    async def check(self, collection_name: str) -> None:
        self.asked.append("check")

    async def delete_collection(self, collection_name: str) -> bool:
        self.asked.append(f"delete {collection_name}")
        return True


async def test_a_file_added_again_keeps_none_of_its_old_chunks(
    rag_service: RAGService, tmp_path: Path
) -> None:
    """A file that shrank would leave its last chunks behind, answering
    searches with text it no longer holds: its old chunks go first."""
    note = tmp_path / "note.md"
    note.write_text("# Note\n\nShort now.")
    store = _Store()
    rag_service.vectorstore = store  # type: ignore[assignment]

    await rag_service.add_file(note, "default")

    # Checked first: a collection another model embedded loses nothing.
    assert store.asked == ["check", f"remove {note.absolute()}", "add 1"]


async def test_an_upload_goes_with_its_source_and_its_collection(
    rag_service: RAGService, tmp_path: Path
) -> None:
    """Whoever removes it (the CLI, the API, Overseer): a kept upload is
    deleted with its source, every one with its collection; a file the
    server held stays, and a name no collection could have touches nothing."""
    rag_service.vectorstore = _Store()  # type: ignore[assignment]
    folder = tmp_path / "sources" / "default"
    folder.mkdir(parents=True)
    (folder / "a.md").write_text("a")
    (folder / "b.md").write_text("b")
    held = tmp_path / "held.md"
    held.write_text("held")

    await rag_service.remove_file(str(folder / "a.md"), "default")
    await rag_service.remove_file(str(held), "default")
    assert not (folder / "a.md").exists() and (folder / "b.md").exists()
    assert held.exists()

    await rag_service.delete_collection("..")
    await rag_service.delete_collection("default")
    assert not folder.exists() and held.exists()


async def test_a_link_planted_for_a_kept_folder_is_never_followed(
    rag_service: RAGService, tmp_path: Path
) -> None:
    """Deleting a collection whose kept folder is a link to elsewhere, or
    removing a source that links into it, leaves what lies outside alone."""
    rag_service.vectorstore = _Store()  # type: ignore[assignment]
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "keep.md").write_text("mine")
    (tmp_path / "sources").mkdir()
    (tmp_path / "sources" / "docs").symlink_to(elsewhere)

    await rag_service.delete_collection("docs")

    assert (elsewhere / "keep.md").read_text() == "mine"
