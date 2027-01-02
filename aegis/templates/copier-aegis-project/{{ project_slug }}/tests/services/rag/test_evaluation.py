"""Scoring a collection on the questions it should answer."""

import json
from pathlib import Path

import pytest

from app.services.rag.evaluation import (
    QUESTIONS_FILE,
    Question,
    QuestionsError,
    evaluate,
    load_questions,
)
from app.services.rag.models import SearchResult
from app.services.rag.service import RAGService


class Answers:
    """A service whose search returns chunks of these files, in order."""

    def __init__(self, *sources: str) -> None:
        self.sources = sources

    async def search(self, *_: object) -> list[SearchResult]:
        return [
            SearchResult(content="x", metadata={"source": s}, score=0.5, rank=n)
            for n, s in enumerate(self.sources, 1)
        ]


def _ask(*expected: str) -> list[Question]:
    return [Question(question="q", expected=list(expected))]


async def test_rank_counts_files_not_chunks() -> None:
    service: RAGService = Answers("/a/one.md", "/a/one.md", "/a/two.md")  # type: ignore[assignment]
    scored = await evaluate(service, "default", _ask("two.md"), 5)

    assert scored.answers[0].rank == 2
    assert (scored.hit_rate, scored.mrr) == (1.0, 0.5)


async def test_a_file_name_is_not_matched_by_its_ending() -> None:
    service: RAGService = Answers("/a/mytwo.md")  # type: ignore[assignment]
    scored = await evaluate(service, "default", _ask("two.md"), 5)

    assert scored.answers[0].rank is None
    assert (scored.hit_rate, scored.mrr) == (0.0, 0.0)


async def test_lines_name_what_was_expected_and_found() -> None:
    held = str(Path.cwd() / "docs" / "other.md")
    service: RAGService = Answers(held, "/app/docs/two.md")  # type: ignore[assignment]
    scored = await evaluate(service, "default", _ask("docs/two.md"), 5)

    assert json.loads(scored.lines()) == {
        "id": "q",
        "relevant": ["docs/two.md"],
        "retrieved": ["docs/other.md", "docs/two.md"],
    }


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("other: [{question: q, expected: [a.md]}]", "no questions for 'default'"),
        ("default: [{question: q}]", "expected"),
        ("default: [", "expected"),
        (None, "No questions file"),
    ],
)
def test_a_file_that_asks_nothing_is_said(
    tmp_path: Path, text: str | None, said: str
) -> None:
    path = tmp_path / QUESTIONS_FILE
    if text is not None:
        path.write_text(text)
    with pytest.raises(QuestionsError, match=said):
        load_questions(path, "default")


def test_the_shipped_questions_name_files_the_project_has() -> None:
    for asked in load_questions(Path(QUESTIONS_FILE), "default"):
        assert all(Path(name).is_file() for name in asked.expected)


async def test_reranking_raises_mean_reciprocal_rank(tmp_path: Path) -> None:
    """When the answering file sits at rank 3 in vector order, reranking moves
    it to rank 1 and raises MRR."""
    from app.services.rag.config import RAGServiceConfig
    from app.services.rag.models import Document
    from app.services.rag.reranking import Reranker

    def embed(texts: list[str], question: bool = False) -> list[list[float]]:
        vectors = []
        for text in texts:
            if "decoy-one" in text:
                vectors.append([0.96, 0.28])
            elif "decoy-two" in text:
                vectors.append([0.92, 0.39])
            elif "answering-doc" in text:
                vectors.append([0.80, 0.60])
            else:
                vectors.append([1.0, 0.0])
        return vectors

    config = RAGServiceConfig(
        persist_directory=str(tmp_path / "chromadb"),
        default_top_k=3,
    )
    service = RAGService(config)
    service.vectorstore._create_embedding_function = (  # type: ignore[method-assign]
        lambda key: embed
    )
    await service.vectorstore.add_documents(
        [
            Document(content="decoy-one subject match", metadata={"source": "a.md"}),
            Document(content="decoy-two subject match", metadata={"source": "b.md"}),
            Document(
                content="answering-doc direct answer", metadata={"source": "c.md"}
            ),
        ],
        "default",
        metadata_fields=["source"],
    )

    questions = _ask("c.md")
    before = await evaluate(service, "default", questions, top_k=3)

    service.reranker = Reranker(
        model="cross-encoder/ms-marco-MiniLM-L6-v2",
        scorer=lambda q, texts: [10.0 if "answering-doc" in t else 0.0 for t in texts],
    )
    after = await evaluate(service, "default", questions, top_k=3)

    assert before.answers[0].rank == 3
    assert after.answers[0].rank == 1
    assert after.mrr > before.mrr
    assert (before.mrr, after.mrr) == (pytest.approx(1 / 3), 1.0)
