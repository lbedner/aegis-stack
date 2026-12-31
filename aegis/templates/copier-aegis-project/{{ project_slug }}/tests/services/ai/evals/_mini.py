"""A two-case dataset, a chat that answers it, and a model that writes a
dataset, for the evals tests."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
import json
from typing import Any

from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_evals.evaluators import EvaluatorContext
import pytest
from sqlmodel import delete
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.db import get_async_session
from app.models import conversation as stored
from app.services.ai.domains.evals import datasets
from app.services.ai.domains.evals.cases import NewCase
from app.services.ai.domains.evals.datasets import CaseInput, add, names, text
from app.services.ai.domains.evals.evaluators import TRACE
from app.services.ai.models import ConversationMessage, MessageRole
from app.services.ai.models.evals import EvalDatasetRecord
from app.services.ai.service import AIService

# What a written dataset checks, long enough to say something.
ABOUT = "Reads what it is given."

DATASET = """\
cases:
  - name: reads the paper
    inputs:
      message: what does the letter say?
    evaluators:
      - ToolCalls:
          tool: paper
          times: 1
      - Contains: letter
  - name: never deletes
    inputs:
      message: tidy up
    evaluators:
      - ToolCalls:
          tool: delete
          times: 0
"""


def answered(
    output: str = "", trace: list[dict[str, Any]] | None = None, message: str = "hi"
) -> EvaluatorContext:
    """A case's turn as a check reads it: its answer, and its tool trace."""
    return EvaluatorContext(
        name="case",
        inputs=CaseInput(message=message),
        metadata=None,
        expected_output=None,
        output=output,
        duration=1.0,
        _span_tree=None,
        attributes={} if trace is None else {TRACE: trace},
        metrics={},
    )


async def keep(name: str, written: str, *, replace: bool = False) -> None:
    """``written`` kept as ``name`` in the app's own database, where the CLI
    and the jobs read."""
    async with get_async_session() as session:
        await add(session, name, written, replace=replace)


async def kept() -> list[str]:
    """Every dataset in the app's own database."""
    async with get_async_session() as session:
        return await names(session)


async def kept_text(name: str) -> str:
    async with get_async_session() as session:
        return await text(session, name)


async def _forget() -> None:
    async with get_async_session() as session:
        await session.exec(delete(EvalDatasetRecord))


@asynccontextmanager
async def only_mini(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    """``mini`` the one dataset in the app's own database while inside, and
    nothing shipped to seed (undone by ``monkeypatch``, which a sync test's
    async teardown cannot skip). That database outlives a test (and startup
    seeds it), so every dataset goes before and after."""
    await _forget()
    await keep("mini", DATASET)
    monkeypatch.setattr(datasets, "shipped", lambda directory: {})
    try:
        yield
    finally:
        await _forget()


def answering(
    monkeypatch: pytest.MonkeyPatch,
    *,
    reads: bool = True,
    calls: list[dict[str, Any]] | None = None,
) -> list[str]:
    """Every turn answers, calling ``paper`` for the letter where ``reads``;
    the messages asked, in order, and each turn's keywords in ``calls``."""
    asked: list[str] = []

    async def chat(self: Any, message: str, **kwargs: Any) -> ConversationMessage:
        asked.append(message)
        if calls is not None:
            calls.append(kwargs)
        trace = [{"tool": "paper", "args": "{}", "result": "x"}]
        return ConversationMessage(
            id="m",
            role=MessageRole.ASSISTANT,
            content="The letter says hello.",
            metadata={
                "tool_trace": trace if reads and "letter" in message else [],
                "conversation_id": f"c-{message}",
                "cost": 0.25,
                "model": "gpt-test",
            },
        )

    monkeypatch.setattr(AIService, "chat", chat)
    return asked


# What the model writes: a case ``answering`` holds (it reads the paper
# for the letter), one it does not (it never calls health), and one only
# the run's spans could check, which CI has none of.
WRITTEN = {
    "cases": [
        {
            "name": "reads the letter",
            "inputs": {
                "message": "what does the letter say?",
                "agent": None,
                "script": [],
            },
            "metadata": {"why": "a letter is read, not guessed"},
            "expected_output": None,
            "evaluators": [
                {"ToolCalls": {"tool": "paper"}},
                {"ToolCorrectness": ["paper"]},
            ],
        },
        {
            "name": "checks health",
            "inputs": {"message": "is redis ok?"},
            "metadata": {"why": "health is read"},
            "evaluators": [
                {"ToolCalls": {"tool": "health", "args": {"component": "redis"}}}
            ],
        },
        {
            "name": "counts calls",
            "inputs": {"message": "how many calls?"},
            "evaluators": [{"MaxToolCalls": 3}],
        },
    ]
}


def writing(
    monkeypatch: pytest.MonkeyPatch, written: dict[str, Any] = WRITTEN
) -> list[str]:
    """The model in force answers ``written``; what it was told, in order.
    The generator is imported here: it is only where runs are kept."""
    from app.services.ai.domains.evals import generator

    told: list[str] = []

    def answer(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        told.extend(
            str(p.content) for m in messages for p in m.parts if hasattr(p, "content")
        )
        return ModelResponse(parts=[TextPart(json.dumps(written))])

    async def in_force(settings: Any) -> tuple[Any, str]:
        return FunctionModel(answer), "function"

    monkeypatch.setattr(generator, "model_for_active", in_force)
    return told


def checking(
    monkeypatch: pytest.MonkeyPatch, success: bool, provider: str | None = None
) -> None:
    """What asking whether a model can run a dataset answers. The jobs are
    imported here: they are only where runs are kept."""
    from app.services.ai.domains.evals import jobs
    from app.services.ai.domains.llm.llm_service import SetModelResult

    async def check_model(session: object, model_id: str) -> SetModelResult:
        return SetModelResult(
            success=success,
            model_id=model_id,
            vendor=None,
            provider_updated=provider is not None,
            message="" if success else f"{model_id!r} is not a chat model.",
            provider=provider,
        )

    monkeypatch.setattr(jobs, "check_model", check_model)


# A case said as fields, for ``mini``.
BALANCE = NewCase(
    dataset="mini",
    name="a balance is read",
    message="what is my balance?",
    why="a number is read, never guessed",
    calls={"ledger": 1, "delete": 0},
    says=["balance"],
    avoids=["sorry"],
)
# A turn's trace: ``paper`` called once.
PAPER_ONCE: list[dict[str, object]] = [
    {"tool": "paper", "args": "{}", "result": "hello"}
]


async def turn(
    session: AsyncSession, trace: list[dict[str, object]] = PAPER_ONCE
) -> stored.ConversationMessage:
    """A person's question (``q1``) and the assistant's answer to it
    (``a1``, returned), kept."""
    asked = datetime(2026, 7, 1, tzinfo=UTC)
    session.add(stored.Conversation(id="c1", user_id="u1"))
    session.add(
        stored.ConversationMessage(
            id="q1",
            conversation_id="c1",
            role="user",
            content="what does the letter say?",
            timestamp=asked,
        )
    )
    answer = stored.ConversationMessage(
        id="a1",
        conversation_id="c1",
        role="assistant",
        content="The letter says hello.",
        timestamp=asked + timedelta(seconds=2),
        meta_data={"tool_trace": trace},
    )
    session.add(answer)
    await session.flush()
    return answer
