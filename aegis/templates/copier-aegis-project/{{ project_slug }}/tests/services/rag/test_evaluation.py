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
