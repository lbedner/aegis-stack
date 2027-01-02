"""Whether a collection still finds the right file for a question.

``rag-questions.yaml`` holds, per collection, the questions people ask and
the files that answer each. ``evaluate`` asks them all through the same
search the CLI, the API and Illiana use, and scores the place of the first
right file: hit rate (it came back at all) and MRR (how near the top).
"""

import json
from pathlib import Path, PurePath

import yaml
from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from .models import SearchResult
from .service import RAGService, RAGServiceError

QUESTIONS_FILE = "rag-questions.yaml"


class QuestionsError(RAGServiceError, ValueError):
    """The questions file is missing, or does not read as questions."""


class Question(BaseModel):
    """A question, and the files that answer it: a path or the end of one."""

    question: str = Field(min_length=1)
    expected: list[str] = Field(min_length=1)


class Answer(BaseModel):
    """The files a question brought back, nearest first, each named as
    ``expected`` names it; ``rank`` is the first expected one's place."""

    question: str
    expected: list[str]
    found: list[str]
    rank: int | None


class Evaluation(BaseModel):
    """What a collection answered to all of its questions."""

    answers: list[Answer]

    @property
    def hit_rate(self) -> float:
        return sum(a.rank is not None for a in self.answers) / len(self.answers)

    @property
    def mrr(self) -> float:
        return sum(1 / a.rank for a in self.answers if a.rank) / len(self.answers)

    def lines(self) -> str:
        """One JSON line per question: what answers it, and what came back."""
        rows = [
            {"id": a.question, "relevant": a.expected, "retrieved": a.found}
            for a in self.answers
        ]
        return "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)


def load_questions(path: Path, collection: str) -> list[Question]:
    """The questions ``path`` holds for ``collection``."""
    try:
        read = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        held = TypeAdapter(dict[str, list[Question]]).validate_python(read)
    except FileNotFoundError:
        raise QuestionsError(f"No questions file: {path}") from None
    except (yaml.YAMLError, ValidationError) as e:
        raise QuestionsError(f"{path}: {e}") from None
    if not held.get(collection):
        raise QuestionsError(f"{path} has no questions for '{collection}'")
    return held[collection]


async def evaluate(
    service: RAGService, collection: str, questions: list[Question], top_k: int
) -> Evaluation:
    """``collection`` asked every one of ``questions``."""
    answers = []
    for asked in questions:
        results = await service.search(asked.question, collection, top_k)
        answers.append(_answer(asked, results))
    return Evaluation(answers=answers)


def _answer(asked: Question, results: list[SearchResult]) -> Answer:
    sources = dict.fromkeys(str(r.metadata.get("source", "")) for r in results)
    found = [_named(source, asked.expected) for source in sources]
    ranks = [n for n, name in enumerate(found, 1) if name in asked.expected]
    return Answer(**asked.model_dump(), found=found, rank=min(ranks, default=None))


def _named(source: str, expected: list[str]) -> str:
    """``source`` as ``expected`` names it, else from the project's folder."""
    parts = PurePath(source).parts
    for name in expected:
        end = PurePath(name).parts
        if parts[-len(end) :] == end:
            return name
    path = PurePath(source)
    here = Path.cwd()
    return str(path.relative_to(here)) if path.is_relative_to(here) else source
