"""Tests for RAG document chunking."""

import pytest

from app.services.rag.chunking import DocumentChunker, estimate_chunks
from app.services.rag.models import Document


async def test_a_document_that_fits_is_one_chunk() -> None:
    doc = Document(content="Small content", metadata={"source": "test"})

    (chunk,) = await DocumentChunker(chunk_size=1000).chunk([doc])

    assert chunk.content == "Small content"


@pytest.mark.parametrize("content", ["", "   \n\n   "])
async def test_a_document_with_nothing_in_it_is_no_chunk(content: str) -> None:
    doc = Document(content=content, metadata={"source": "test"})

    assert await DocumentChunker(chunk_size=100).chunk([doc]) == []


async def test_a_long_document_is_cut_into_pieces_that_overlap() -> None:
    # No two characters alike, so a piece is in one place.
    text = "".join(chr(0x4E00 + n) for n in range(500))
    doc = Document(content=text, metadata={"source": "test"})

    chunks = await DocumentChunker(chunk_size=100, chunk_overlap=20).chunk([doc])

    pieces = [chunk.content for chunk in chunks]
    assert max(map(len, pieces)) <= 100
    assert [b[:20] for b in pieces[1:]] == [a[-20:] for a in pieces[:-1]]
    assert pieces[0] + "".join(piece[20:] for piece in pieces[1:]) == text


async def test_a_chunk_says_which_it_is_and_of_what() -> None:
    docs = [
        Document(content="A" * 100, metadata={"source": "a.py", "language": "python"}),
        Document(content="B" * 40, metadata={"source": "b.md"}),
    ]

    chunks = await DocumentChunker(chunk_size=50, chunk_overlap=0).chunk(docs)

    said = ("source", "language", "chunk_index", "total_chunks")
    assert [tuple(chunk.metadata.get(k) for k in said) for chunk in chunks] == [
        ("a.py", "python", 0, 2),
        ("a.py", "python", 1, 2),
        ("b.md", None, 0, 1),
    ]


@pytest.mark.parametrize("size", [0, -1])
async def test_a_size_that_is_none_is_refused(size: int) -> None:
    """0 was once taken for the default, and a negative one never ended."""
    with pytest.raises(ValueError, match="chunk_size"):
        DocumentChunker(chunk_size=size)
    with pytest.raises(ValueError, match="chunk_size"):
        await DocumentChunker(chunk_size=100).chunk([], chunk_size=size)


@pytest.mark.parametrize(("asked", "kept"), [(900, 900), (1000, 999)])
def test_the_smallest_chunk_kept_is_as_asked_but_below_the_largest(
    asked: int, kept: int
) -> None:
    """At the chunk's own size every chunk would be left out."""
    assert DocumentChunker(1000, min_chunk_size=asked).min_chunk_size == kept


@pytest.mark.parametrize(
    ("length", "size", "overlap", "chunks"),
    [(100, 1000, 200, 1), (100, 100, 0, 1), (1000, 200, 0, 5), (1000, 200, 50, 7)],
)
def test_the_number_of_chunks_is_estimated(
    length: int, size: int, overlap: int, chunks: int
) -> None:
    assert estimate_chunks(length, size, overlap) == chunks


async def test_no_chunk_is_only_the_overlap_of_the_one_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A long paragraph split again can leave a piece that is nothing but the
    overlap carried from the chunk before: the same text twice in the index,
    and a chunk the line mapping cannot place after the one before it."""
    from app.services.rag import chunking

    paragraphs = []  # every word its own, so one chunk inside another is a copy
    for n in range(4):
        paragraphs.append(f"## Section {n}")
        paragraphs.append(" ".join(f"w{n}x{i}" for i in range(15 + 20 * n)))
    text = "\n\n".join(paragraphs)
    unplaced: list[str] = []
    monkeypatch.setattr(
        chunking.logger,
        "warning",
        lambda event, **_: unplaced.append(event),
    )

    chunks = await DocumentChunker(chunk_size=200, chunk_overlap=40).chunk(
        [Document(content=text, metadata={"source": "a.md", "language": "markdown"})]
    )

    pieces = [c.content for c in chunks]
    assert not [b for a, b in zip(pieces, pieces[1:], strict=False) if b in a]
    assert unplaced == []
