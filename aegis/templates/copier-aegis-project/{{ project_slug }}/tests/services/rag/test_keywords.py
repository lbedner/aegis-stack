"""A search has a keyword leg beside the vectors: a chunk that holds a
name the question spells out (a function, a setting, a file) is found
whatever its embedding says, and comes first. A question in plain words
names nothing, so it ranks as the vectors alone rank it.
"""

from pathlib import Path

import pytest

pytest.importorskip("app.services.rag", reason="no RAG in this stack")

from app.services.rag import keywords  # noqa: E402
from app.services.rag.models import Document, SearchResult  # noqa: E402
from app.services.rag.shaping import ranked  # noqa: E402
from app.services.rag.vectorstore import VectorStoreManager  # noqa: E402
from tests.services.rag.fakes import by_length  # noqa: E402


@pytest.mark.parametrize(
    ("question", "names"),
    [
        ("where is the dropdown placed on the page?", []),
        ("How does placeDropdown work", ["placeDropdown"]),
        (
            "what reads RAG_CHUNK_SIZE in app/core/config.py?",
            ["RAG_CHUNK_SIZE", "app/core/config.py"],
        ),
        ('the `Server` tuple and "retire"', ["Server", "retire"]),
        (
            "is check_inference_health async, or check_inference_health cached?",
            ["check_inference_health"],
        ),
        # A word a sentence has is no name: an acronym, "e.g.", a lone
        # "v2", one joined by a hyphen or a slash; quoted, it is.
        (
            "HTTPException or v2, e.g. a read-only and/or `kebab-name` API",
            ["HTTPException", "kebab-name"],
        ),
    ],
)
def test_a_question_names_what_looks_like_code_or_is_quoted(
    question: str, names: list[str]
) -> None:
    assert keywords.names(question) == names


def _result(score: float, matched: list[str]) -> SearchResult:
    return SearchResult(content="", metadata={}, score=score, rank=1, matched=matched)


def test_what_holds_more_of_the_names_is_first_then_the_nearest() -> None:
    both, one, near, far = (
        _result(0.1, ["a", "b"]),
        _result(0.2, ["a"]),
        _result(0.9, []),
        _result(0.3, []),
    )
    assert ranked([far, near, one, both]) == [both, one, near, far]


@pytest.fixture
async def code(tmp_path: Path) -> VectorStoreManager:
    """A collection whose one chunk naming ``placeDropdown`` is the
    farthest from any short question: five short ones are nearer."""
    store = VectorStoreManager(persist_directory=str(tmp_path))
    store._embedding = by_length  # type: ignore[method-assign]
    short = [f"a menu opens under its button, number {n}" for n in range(5)]
    named = "function placeDropdown(details) { " + "// places the menu " * 20 + "}"
    chunks = [
        Document(content=text, metadata={"source": f"/app/{n}.md", "start_line": 1})
        for n, text in enumerate([*short, named])
    ]
    await store.add_documents(chunks, "code", metadata_fields=["source", "start_line"])
    return store


@pytest.mark.asyncio
async def test_a_chunk_holding_a_searched_name_comes_first(
    code: VectorStoreManager,
) -> None:
    # One result asked for: the vectors alone never reach the named chunk.
    [first] = await code.search("where is placeDropdown defined", "code", top_k=1)
    assert first.metadata["source"] == "/app/5.md"
    assert first.matched == ["placeDropdown"]
    # Its score is still how near it is: low, and said as it is.
    assert 0.0 <= first.score < 1.0

    found = await code.search("where is placeDropdown defined", "code", top_k=3)
    assert [r.rank for r in found] == [1, 2, 3]
    assert [bool(r.matched) for r in found] == [True, False, False]


@pytest.mark.asyncio
async def test_a_name_nothing_holds_ranks_as_the_vectors_do(
    code: VectorStoreManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    question = "where is pinDropdown defined"
    hybrid = await code.search(question, "code", top_k=3)
    monkeypatch.setattr(keywords, "names", lambda query: [])
    vectors = await code.search(question, "code", top_k=3)

    assert hybrid == vectors and all(not r.matched for r in hybrid)
