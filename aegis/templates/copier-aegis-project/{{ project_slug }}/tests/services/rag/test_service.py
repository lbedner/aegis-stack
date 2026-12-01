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


class TestRAGService:
    """Tests for RAGService."""

    @pytest.mark.asyncio
    async def test_load_documents(
        self, rag_service: RAGService, sample_codebase: Path
    ) -> None:
        """Test loading documents."""
        docs = await rag_service.load_documents(sample_codebase)

        assert len(docs) == 2
        extensions = [d.metadata["extension"] for d in docs]
        assert ".py" in extensions
        assert ".md" in extensions

    @pytest.mark.asyncio
    async def test_load_documents_with_filter(
        self, rag_service: RAGService, sample_codebase: Path
    ) -> None:
        """Test loading with extension filter."""
        docs = await rag_service.load_documents(sample_codebase, extensions=[".py"])

        assert len(docs) == 1
        assert docs[0].metadata["extension"] == ".py"

    @pytest.mark.asyncio
    async def test_load_documents_nonexistent_path(
        self, rag_service: RAGService
    ) -> None:
        """Test loading from non-existent path raises error."""
        with pytest.raises(LoaderError):
            await rag_service.load_documents("/nonexistent/path")

    @pytest.mark.asyncio
    async def test_chunk_documents(
        self, rag_service: RAGService, sample_codebase: Path
    ) -> None:
        """Test chunking documents."""
        docs = await rag_service.load_documents(sample_codebase)
        chunks = await rag_service.chunk_documents(docs)

        assert len(chunks) >= len(docs)
        for chunk in chunks:
            assert "chunk_index" in chunk.metadata

    @pytest.mark.asyncio
    async def test_full_indexing_workflow(
        self, rag_service: RAGService, sample_codebase: Path
    ) -> None:
        """Test complete load -> chunk -> index workflow."""
        # Load documents
        docs = await rag_service.load_documents(sample_codebase)
        assert len(docs) == 2

        # Chunk documents
        chunks = await rag_service.chunk_documents(docs)
        assert len(chunks) >= 2

        # Index documents
        stats = await rag_service.index_documents(chunks, "test_codebase")
        assert stats.documents_added == len(chunks)

    @pytest.mark.asyncio
    async def test_refresh_index(
        self, rag_service: RAGService, sample_codebase: Path
    ) -> None:
        """Test refresh_index convenience method."""
        stats = await rag_service.refresh_index(sample_codebase, "refresh_test")

        assert stats.documents_added > 0
        assert stats.collection_name == "refresh_test"

    @pytest.mark.asyncio
    async def test_search_indexed_content(
        self, rag_service: RAGService, sample_codebase: Path
    ) -> None:
        """Test searching indexed content."""
        # Index codebase
        await rag_service.refresh_index(sample_codebase, "search_test")

        # Search for function
        results = await rag_service.search(
            "how to calculate sum", "search_test", top_k=3
        )

        assert len(results) > 0

    @pytest.mark.asyncio
    async def test_collection_management(
        self, rag_service: RAGService, sample_codebase: Path
    ) -> None:
        """Test collection listing and deletion."""
        # Create a collection
        await rag_service.refresh_index(sample_codebase, "manage_test")

        # List collections
        collections = await rag_service.list_collections()
        assert "manage_test" in collections

        # Get stats
        stats = await rag_service.vectorstore.get_collection_info("manage_test")
        assert stats is not None
        assert stats.count > 0  # Total chunks
        assert stats.doc_count > 0  # Unique documents

        # Delete collection
        deleted = await rag_service.delete_collection("manage_test")
        assert deleted

        # Verify deletion
        collections = await rag_service.list_collections()
        assert "manage_test" not in collections

    def test_service_status(self, rag_service: RAGService) -> None:
        """Test service status reporting."""
        status = rag_service.get_service_status()

        assert status["enabled"] is True
        assert "persist_directory" in status
        assert "chunk_size" in status

    def test_validate_service(self, rag_service: RAGService) -> None:
        """Test service validation."""
        errors = rag_service.validate_service()

        # Should have no errors with valid config
        assert len(errors) == 0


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


@pytest.mark.asyncio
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


@pytest.mark.asyncio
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


@pytest.mark.asyncio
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
