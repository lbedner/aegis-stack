"""Why a turn's answer has not started, said while the stream is quiet.

Every chat stream (``sse.turn_stream``) sends a ``waiting`` frame while
nothing is arriving: how long, and why when the turn's model runs on this
machine (its engine says whether the model is loaded). A cloud model, or a
stack without the inference component, waits on a plain stopwatch.
"""

import asyncio
from collections.abc import AsyncIterator
import contextvars
from datetime import UTC, datetime
import functools
import json
from typing import Any

import httpcore
import httpx
import pytest

from app.components.backend.api.ai import sse
from app.core.discovery import present
from app.services.ai.domains.chat.self_context import (
    begin_turn_context,
    record_turn_context,
)
from app.services.ai.domains.llm import waiting
from app.services.ai.service import StreamingMessage

INFERENCE = present("app.components.inference")


def _turn(provider: str, model: str) -> None:
    begin_turn_context()
    record_turn_context(provider=provider, model=model)


class TestTheReason:
    async def test_before_the_prompt_is_built_there_is_none(self) -> None:
        """Nothing has gone to a model yet: there is nothing to explain."""
        fresh = contextvars.Context()
        reason = asyncio.create_task(waiting.waiting_reason(), context=fresh)
        assert await reason is None

    async def test_a_cloud_model_has_none(self) -> None:
        _turn("openai", "gpt-4o")
        assert await waiting.waiting_reason() is None

    @pytest.mark.skipif(not INFERENCE, reason="no inference component")
    async def test_a_local_model_asks_its_engine(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import app.components.inference as inference

        asked: list[tuple[str, str]] = []

        class Engine:
            def __init__(self, name: str) -> None:
                self.name = name

            async def waiting_reason(self, model: str) -> str:
                asked.append((self.name, model))
                return "loading"

        monkeypatch.setattr(inference, "get_inference_engine", Engine)
        _turn("llamacpp", "qwen")

        assert await waiting.waiting_reason() == "loading"
        assert asked == [("llamacpp", "qwen")]

    @pytest.mark.skipif(not INFERENCE, reason="no inference component")
    @pytest.mark.parametrize(("said", "asks"), [("thinking", 1), ("loading", 2)])
    async def test_a_model_found_thinking_is_not_asked_after(
        self, monkeypatch: pytest.MonkeyPatch, said: str, asks: int
    ) -> None:
        """Asked every quiet stretch, the engine was read every two seconds
        of every tool run and model round. A model in memory stays so for
        the turn; one loading is asked again until it is in."""
        import app.components.inference as inference

        asked: list[str] = []

        class Engine:
            def __init__(self, name: str) -> None:
                pass

            async def waiting_reason(self, model: str) -> str:
                asked.append(model)
                return said

        monkeypatch.setattr(inference, "get_inference_engine", Engine)
        _turn("ollama", "qwen")

        assert [await waiting.waiting_reason() for _ in range(2)] == [said, said]
        assert len(asked) == asks

    async def test_without_the_inference_component_there_is_none(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(waiting, "INFERENCE", False)
        _turn("ollama", "qwen")
        assert await waiting.waiting_reason() is None


def _progress(total: int, cache: int, processed: int, time_ms: int) -> bytes:
    """One chunk of llama-server's stream with ``return_progress`` on, as it
    sends it: a role-only delta carrying how far the prompt's read is."""
    chunk = {
        "choices": [{"index": 0, "delta": {"role": "assistant", "content": None}}],
        "object": "chat.completion.chunk",
        "prompt_progress": {
            "total": total,
            "cache": cache,
            "processed": processed,
            "time_ms": time_ms,
        },
    }
    return f"data: {json.dumps(chunk)}\n\n".encode()


async def _through_tee(*pieces: bytes) -> tuple[bytes, waiting.Prefill]:
    """``pieces`` served as the server's reads, through the tee; a line cut
    across two reads must still count."""
    import httpx

    class Pieces(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            for piece in pieces:
                yield piece

    class Server(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, stream=Pieces())

    seen = waiting.watch_prefill()
    async with httpx.AsyncClient(transport=waiting.PrefillTee(Server())) as client:
        async with client.stream("POST", "http://llama/v1/chat") as response:
            body = b"".join([part async for part in response.aiter_raw()])
    return body, seen


class TestPrefill:
    """llama-server reads a long prompt for minutes before its first token
    (prefill), and says how far it is in the stream itself when asked
    (``return_progress``). The words are pushed as it reads: no poll."""

    async def test_the_stream_passes_untouched_and_its_progress_is_kept(
        self,
    ) -> None:
        first = _progress(37_000, 14_000, 16_000, 10_000)
        second = _progress(37_000, 14_000, 20_480, 32_000)
        half = len(second) // 2
        body, seen = await _through_tee(first, second[:half], second[half:])

        assert body == first + second
        assert (seen.total, seen.cache, seen.processed, seen.time_ms) == (
            37_000,
            14_000,
            20_480,
            32_000,
        )

    async def test_a_stream_without_progress_leaves_nothing(self) -> None:
        _, seen = await _through_tee(b'data: {"choices": []}\n\n', b"data: [DONE]\n\n")
        assert seen.label() is None

    def test_reading_says_prefill_how_far_and_how_fast(self) -> None:
        seen = waiting.Prefill(
            total=37_000, cache=14_000, processed=20_480, time_ms=32_000
        )
        # Speed counts only what was read: the cached part came for free.
        assert seen.label() == "prefill 55% · 20,480 / 37,000 · 202/s · 14,000 cached"

    def test_nothing_cached_and_just_started_says_less(self) -> None:
        assert waiting.Prefill(total=6_782).label() == "prefill 0% · 0 / 6,782"

    def test_once_read_it_has_nothing_to_say(self) -> None:
        """The prompt is in; what follows is the model's own (thinking)."""
        seen = waiting.Prefill(total=6_782, processed=6_782, time_ms=32_000)
        assert seen.label() is None


async def test_a_prompt_being_read_shows_its_progress_while_quiet(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """What the server pushes mid-read reaches the next waiting frame, over
    the turn's reason."""

    async def explain() -> str:
        return "thinking"

    async def reads_then_text() -> AsyncIterator[StreamingMessage]:
        seen.total, seen.processed = 1_000, 500
        await asyncio.sleep(0.2)
        yield _message()

    seen = waiting.Prefill()
    _quick(monkeypatch)
    monkeypatch.setattr(sse, "waiting_reason", explain)
    monkeypatch.setattr(sse, "watch_prefill", lambda: seen)
    frames = _frames([f async for f in sse._events(reads_then_text())])

    waits = [data for name, data in frames if name == "waiting"]
    assert waits and waits[-1]["reason"] == "prefill 50% · 500 / 1,000"


def _frames(body: list[str]) -> list[tuple[str, dict[str, object]]]:
    pairs = []
    for frame in body:
        head, data = frame.strip().split("\n")
        pairs.append((head.removeprefix("event: "), json.loads(data[6:])))
    return pairs


def _quick(monkeypatch: pytest.MonkeyPatch) -> None:
    """A stream that counts as quiet after 0.05s."""
    monkeypatch.setattr(
        sse, "announce_waiting", functools.partial(sse.announce_waiting, every=0.05)
    )


def _message(**metadata: object) -> StreamingMessage:
    return StreamingMessage(
        content="hi",
        is_final=False,
        is_delta=True,
        message_id="m",
        conversation_id="c",
        timestamp=datetime.now(UTC),
        metadata=metadata,
    )


async def test_a_running_tool_is_not_the_model_thinking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Quiet while a tool runs: the model is not thinking, so its engine
    is not asked, and the wait has no reason."""
    asked: list[bool] = []

    async def explain() -> str:
        asked.append(True)
        return "thinking"

    async def tool_then_text() -> AsyncIterator[StreamingMessage]:
        yield _message(event="tool", tool="run_code")
        await asyncio.sleep(0.2)
        yield _message()

    _quick(monkeypatch)
    monkeypatch.setattr(sse, "waiting_reason", explain)
    frames = _frames([f async for f in sse._events(tool_then_text())])

    waits = [data for name, data in frames if name == "waiting"]
    assert waits and all(wait["reason"] is None for wait in waits)
    assert asked == []


async def test_quiet_after_the_model_starts_thinking_says_why(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Thinking is a trail row, not a tool: the quiet after it is the
    model's, so its engine is asked why."""

    async def explain() -> str:
        return "thinking"

    async def thinking_then_text() -> AsyncIterator[StreamingMessage]:
        yield _message(event="tool", tool="", label="Thinking")
        await asyncio.sleep(0.2)
        yield _message()

    _quick(monkeypatch)
    monkeypatch.setattr(sse, "waiting_reason", explain)
    frames = _frames([f async for f in sse._events(thinking_then_text())])

    waits = [data for name, data in frames if name == "waiting"]
    assert waits and all(wait["reason"] == "thinking" for wait in waits)


async def test_a_quiet_stream_sends_how_long_and_why(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def explain() -> str:
        return "loading"

    async def slow() -> AsyncIterator[StreamingMessage]:
        await asyncio.sleep(0.2)
        yield StreamingMessage(
            content="hi",
            is_final=False,
            is_delta=True,
            message_id="m",
            conversation_id="c",
            timestamp=datetime.now(UTC),
        )

    _quick(monkeypatch)
    monkeypatch.setattr(sse, "waiting_reason", explain)
    frames = _frames([f async for f in sse._events(slow())])

    names = [name for name, _ in frames]
    assert names[0] == "connect" and "chunk" in names
    waits = [data for name, data in frames if name == "waiting"]
    assert waits and names.index("waiting") < names.index("chunk")
    # The words the bubble shows are the server's.
    assert waits[0] == {"seconds": 0, "reason": "loading", "label": "loading - 0s"}


async def test_a_connection_that_never_opened_is_tried_again() -> None:
    """A container's connection to a server on the host hangs now and then
    (about one in four hundred, Docker Desktop to Splash, 2026-12-22), and
    one alone ended a call. Nothing was asked on it, so it is opened again,
    and given up on sooner than a person waits."""
    tried: list[float | None] = []

    class Hangs(httpcore.AsyncNetworkBackend):
        async def connect_tcp(
            self,
            host: str,
            port: int,
            timeout: float | None = None,
            local_address: str | None = None,
            socket_options: Any = None,
        ) -> httpcore.AsyncNetworkStream:
            tried.append(timeout)
            if len(tried) == 1:
                raise httpcore.ConnectTimeout
            return httpcore.AsyncMockStream([b"HTTP/1.1 200 OK\r\n\r\n"])

        async def sleep(self, seconds: float) -> None:
            return None

    tee = waiting.PrefillTee()
    tee._inner._pool._network_backend = Hangs()  # type: ignore[attr-defined]
    async with httpx.AsyncClient(transport=tee, timeout=600) as client:
        assert (await client.get("http://splash/")).status_code == 200
    assert tried == [waiting.CONNECT_SECONDS] * 2
