"""A live call from the chat surface: one path for every engine.

The page opens the mount's WebSocket; the server opens the engine's
realtime session and carries the audio both ways, telling the page what
the call is doing. Tested on the Overseer's mount; every mount gets the
same socket under its own path.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import replace
from importlib.util import find_spec
import json
import queue
import threading
from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic_ai.messages import (
    FunctionToolCallEvent,
    FunctionToolResultEvent,
    PartEndEvent,
    PartStartEvent,
    RealtimeSessionErrorEvent,
    RealtimeTurnCompleteEvent,
    SpeechPart,
    ToolCallPart,
    ToolReturnPart,
)
import pytest
from starlette.websockets import WebSocketDisconnect

from app.components.web_frontend import overseer_access
from app.components.web_frontend.chat_surface import ChatSurface
from app.components.web_frontend.overseer_ai_chat import OVERSEER
from app.components.web_frontend.routes.partials import chat_live, chat_live_lines
from app.core.config import settings
from app.core.tools import current_owner_user_id, current_subject
from app.services.ai.domains.chat.page_actions import page_action
from app.services.ai.domains.voice import realtime_calls
from app.services.ai.domains.voice.lines import line
from app.services.ai.service import VOICE_AGENT_SLUG
from app.services.shared.deps import get_optional_owner_user_id
from tests._pages import LANDING
from tests._realtime import ENGINE, VOICE, FakeRealtime, FakeSession
from tests._session import opens
from tests._voice_catalog import seed_engines
from tests.web.overseer import AI, sign_in, status_with

SOCKET = f"{OVERSEER.path}/live/ws"
# A screenshot as the page sends it: shrunk and base64'd by chat.js.
SHOT = {"media_type": "image/png", "data_b64": "c2hvdA==", "name": "shot.png"}
# What a look at a picture costs: a turn of the call's agent.
LOOK_COST = 0.02


@pytest.fixture
def client(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    sign_in(app, monkeypatch, status_with(services=[AI]))

    async def signed_in() -> None:
        return None

    # The socket's own guard reads the session cookie; signed in here.
    app.dependency_overrides[overseer_access.overseer_socket_gate] = signed_in
    return TestClient(app)


def _plays(monkeypatch: pytest.MonkeyPatch, next_: Callable[[], FakeRealtime]) -> None:
    """Each session a call opens is ``next_``'s, knowing who it was
    ``built`` for."""

    async def engine_now() -> tuple[Any, dict[str, Any]]:
        return ENGINE, {"label": ENGINE.llm.title}

    async def realtime_for(*args: Any, **kwargs: Any) -> Any:
        fake = next_()
        fake.built = kwargs
        return fake, kwargs["agent_slug"] or "assistant"

    monkeypatch.setattr(chat_live, "_engine_now", engine_now)
    monkeypatch.setattr(realtime_calls, "realtime_for", realtime_for)


@pytest.fixture
def gemini(monkeypatch: pytest.MonkeyPatch) -> FakeRealtime:
    """A call on Gemini Live, its session played by a fake: you say hi, a
    step runs, it answers, and it ends the call."""
    # the page has her voice from her events
    monkeypatch.setattr(FakeSession, "voiced", True)
    fake = FakeRealtime(
        [
            PartStartEvent(index=0, part=SpeechPart(speaker="user", transcript="")),
            PartEndEvent(index=0, part=SpeechPart(speaker="user", transcript="Hi")),
            FunctionToolCallEvent(
                part=ToolCallPart(
                    tool_name="run_code",
                    args={"code": "result = await report()"},
                    tool_call_id="t1",
                )
            ),
            PartEndEvent(
                index=1, part=SpeechPart(speaker="assistant", transcript="Hello!")
            ),
            FunctionToolCallEvent(
                part=ToolCallPart(
                    tool_name=realtime_calls.END_CALL, args={}, tool_call_id="e1"
                )
            ),
            FunctionToolResultEvent(
                part=ToolReturnPart(
                    tool_name=realtime_calls.END_CALL, content="", tool_call_id="e1"
                )
            ),
            RealtimeTurnCompleteEvent(),
        ],
        after_audio=True,
    )

    _plays(monkeypatch, lambda: fake)
    return fake


@pytest.fixture
def ended(monkeypatch: pytest.MonkeyPatch) -> threading.Event:
    """Set once the server has finished the call, its last writes made.

    The test client cancels the app as it leaves the socket, so a call still
    saving would be cut off mid-write and leak its database connection; a
    later test's teardown then hangs collecting it. A test hangs up and
    waits for this before it leaves."""
    done = threading.Event()
    drive = realtime_calls.drive

    async def driven(*args: Any, **kwargs: Any) -> Any:
        try:
            return await drive(*args, **kwargs)
        finally:
            done.set()

    monkeypatch.setattr(realtime_calls, "drive", driven)
    return done


# On a call: its socket and the ``ready`` it answered with; hung up on the
# way out, once the server has finished the call.
Call = Callable[..., AbstractContextManager[tuple[Any, dict[str, Any]]]]


@pytest.fixture
def call(ended: threading.Event) -> Call:
    @contextmanager
    def on(client: TestClient, url: str = SOCKET) -> Iterator[Any]:
        with client.websocket_connect(url) as ws:
            ready = ws.receive_json()
            assert ready["type"] == "ready"
            yield ws, ready
            ws.close()
            assert ended.wait(5)

    return on


@contextmanager
def _refused() -> Iterator[Any]:
    """A call that never opens, and why."""
    with pytest.raises(WebSocketDisconnect) as why:
        yield why
    assert why.value.code == 1008


@pytest.fixture
def ends() -> tuple[queue.Queue[str], Callable[[ChatSurface, str], Awaitable[None]]]:
    """How each call ended, as a mount's ``on_call_end`` heard it.

    The hook runs after the call's last writes, so waiting on it is
    waiting for the server to finish the call (``ended``)."""
    heard: queue.Queue[str] = queue.Queue()

    async def on_call_end(bound: ChatSurface, how: str) -> None:
        heard.put(how)

    return heard, on_call_end


async def _let_in() -> None:
    return None


async def _no_engine() -> tuple[None, None]:
    return None, None


def _calls(mount: ChatSurface) -> TestClient:
    """A mount's socket alone, its caller signed in as owner 7."""
    calls = FastAPI()
    calls.include_router(chat_live.live_router(mount, _let_in))

    async def owner() -> int:
        return 7

    calls.dependency_overrides[get_optional_owner_user_id] = owner
    return TestClient(calls)


def _hear(ws: Any, until: str) -> tuple[list[bytes], list[dict[str, Any]]]:
    """What the page heard and was told, up to the first event of a type."""
    heard: list[bytes] = []
    told: list[dict[str, Any]] = []
    for _ in range(50):  # a bound, never a hang
        message = ws.receive()
        if message.get("bytes"):
            heard.append(message["bytes"])
        elif message.get("text"):
            told.append(json.loads(message["text"]))
            if told[-1]["type"] == until:
                break
    return heard, told


def _looks(
    monkeypatch: pytest.MonkeyPatch, answer: str, *, fail: bool = False
) -> list[dict[str, Any]]:
    """The call agent's typed turns on what it was shown, played by a fake."""
    turns: list[dict[str, Any]] = []

    async def chat(message: str, **kwargs: Any) -> Any:
        turns.append({"message": message, **kwargs})
        if fail:
            raise RuntimeError("the model is down")
        return SimpleNamespace(content=answer, metadata={"cost": LOOK_COST})

    monkeypatch.setattr(chat_live.ai_service, "chat", chat)
    return turns


class TestTheCall:
    def test_a_call_to_build_a_stack_opens_on_it(
        self,
        client: TestClient,
        gemini: FakeRealtime,
        call: Call,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(chat_live, "HEARD_AFTER_ANSWER_SECONDS", 0.0)
        with call(client, f"{SOCKET}?opening=build") as (ws, _):
            ws.receive_bytes()  # she has started speaking
            ws.send_json({"type": "answered"})
            ws.send_bytes(b"\x10\x20")  # you answer her; she says goodbye
            _hear(ws, "saved")
        assert gemini.live.sent[0] == line("building")

    def test_it_carries_the_audio_both_ways(
        self,
        client: TestClient,
        gemini: FakeRealtime,
        call: Call,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(chat_live, "HEARD_AFTER_ANSWER_SECONDS", 0.0)
        with call(client) as (ws, ready):
            voice = ws.receive_bytes()  # she has started speaking
            ws.send_json({"type": "answered"})  # the page plays her
            ws.send_bytes(b"\x10\x20")
            _, told = _hear(ws, "saved")

        assert gemini.built["agent_slug"] == VOICE_AGENT_SLUG  # her voice answers
        assert (ready["input_rate"], ready["output_rate"]) == (16_000, 24_000)
        assert ready["conversation_id"]  # a call without one starts one
        assert ready["engine"] == {"label": "Gemini 3.8 Live"}
        assert ready["chooses"] is False  # it answers every turn
        # How long you go unheard waiting on her opening: the page stops its
        # ringback then, so the tone never reaches an open mic.
        assert ready["deaf_for"] == chat_live.DEAF_UNTIL_OPENED_SECONDS
        assert voice == VOICE  # its voice, as the model spoke it
        assert gemini.live.audio == [b"\x10\x20"]  # yours, as the page sent it
        assert gemini.live.sent == [line("greeting")]  # it speaks first
        # You were heard from your first word to your last: Gemini reports
        # no onset of speech, so no quiet is counted in between.
        assert told[0] == {"type": "hearing"}
        assert [t["text"] for t in told if t["type"] == "said"] == ["Hello!"]
        # Each step as it runs, labelled as the thread's trail labels it.
        steps = [t.get("label") for t in told if t["type"] == "working"]
        assert steps == ["run_code: result = await report()"]
        # It ended the call: the page hangs up once the goodbye has played.
        assert {"type": "hang_up"} in told
        assert told[-1]["type"] == "saved"  # the thread reloads

    def test_you_are_not_heard_until_the_page_plays_her_opening(
        self,
        client: TestClient,
        gemini: FakeRealtime,
        call: Call,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """An "um" heard before its greeting began GPT-Live's voice
        answered itself, then it said the greeting too (2026-11-16); and
        heard as her first word left the server, the ring's tail and her
        opening through the speakers took a turn ("诶!", "이?", "ChatGPT",
        2026-12-09). Until the page says it plays her, what it sends goes
        on as silence of the same length."""
        monkeypatch.setattr(chat_live, "HEARD_AFTER_ANSWER_SECONDS", 0.0)
        gemini.live.speaks_after_audio = True
        with call(client) as (ws, _):
            ws.send_bytes(b"\x10\x20")  # before she has said a word
            while not ws.receive().get("bytes"):  # until her first word
                pass
            ws.send_bytes(b"\x30\x40")  # sent, not yet playing on the page
            ws.send_json({"type": "answered"})
            ws.send_bytes(b"\x50\x60")
            _hear(ws, "saved")

        assert gemini.live.audio == [b"\x00\x00", b"\x00\x00", b"\x50\x60"]

    def test_talked_over_she_is_cut_where_the_page_had_played_to(
        self,
        client: TestClient,
        gemini: FakeRealtime,
        call: Call,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Her voice reaches the page faster than it plays, so only the page
        knows how much was heard: told, the session cuts her turn there and
        the page drops the rest (unsaid, she talked on over you)."""
        monkeypatch.setattr(gemini.live, "profile", {"supports_interruption": True})
        with call(client) as (ws, _):
            ws.send_json({"type": "played", "bytes": 2})
            _, told = _hear(ws, "interrupted")

        assert gemini.live.interrupted == [2]
        assert told[-1] == {"type": "interrupted"}

    @pytest.mark.parametrize(
        ("interruptible", "played"),
        [
            (False, 2),  # GPT-Live: it takes no interrupting
            (True, -1),  # no place in her voice
            (True, "2"),
        ],
    )
    def test_a_cut_it_cannot_make_is_not_asked_for(
        self,
        client: TestClient,
        gemini: FakeRealtime,
        call: Call,
        monkeypatch: pytest.MonkeyPatch,
        interruptible: bool,
        played: Any,
    ) -> None:
        profile = {"supports_interruption": interruptible}
        monkeypatch.setattr(gemini.live, "profile", profile)
        with call(client) as (ws, _):
            ws.send_json({"type": "played", "bytes": played})

        assert gemini.live.interrupted == []

    def test_the_page_cues_its_check_in_and_goodbye(
        self, client: TestClient, gemini: FakeRealtime, call: Call
    ) -> None:
        """No provider ends a call on quiet: the page counts it
        (call-state.js) and names a line; the assistant says the server's,
        and nothing the page made up."""
        with call(client) as (ws, _):
            ws.send_bytes(b"\x10\x20")  # the fake plays once it hears you
            ws.send_json({"type": "cue", "line": "check_in"})
            ws.send_json({"type": "cue", "line": "goodbye"})
            ws.send_json({"type": "cue", "line": "anything else"})
        assert gemini.live.sent[1:] == [
            line("check_in"),
            line("goodbye"),
        ]

    def test_a_picture_shown_on_the_call_is_looked_at_and_spoken_of(
        self,
        client: TestClient,
        gemini: FakeRealtime,
        call: Call,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A picture goes up the socket: the call's agent looks at it in a
        turn of the conversation, and the assistant says what it saw
        without leaving the call."""
        turns = _looks(monkeypatch, "A **transfer** screen.")
        with call(client) as (ws, ready):
            ws.send_json({"type": "shown", "image": SHOT})
            _, told = _hear(ws, "looked")

        (turn,) = turns
        assert turn["message"] == line("shown")
        assert turn["hand_over"] is False  # a look does not take the thread
        assert turn["conversation_id"] == ready["conversation_id"]
        assert [(a.media_type, a.decoded()) for a in turn["attachments"]] == [
            ("image/png", b"shot")
        ]
        assert line("saw", seen="A transfer screen.") in gemini.live.sent
        assert told[-1] == {"type": "looked"}

    def test_a_file_that_is_not_a_picture_still_ends_the_look(
        self,
        client: TestClient,
        gemini: FakeRealtime,
        call: Call,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The page shows it working once it sends; a refusal must still
        tell it the look is over, or the call bar stays on working."""
        turns = _looks(monkeypatch, "unused")
        with call(client) as (ws, _):
            ws.send_json({"type": "shown", "image": {**SHOT, "media_type": "x/pdf"}})
            _, told = _hear(ws, "looked")
        assert told[-1] == {"type": "looked"}
        assert turns == []

    def test_a_failed_look_is_said_and_the_call_goes_on(
        self,
        client: TestClient,
        gemini: FakeRealtime,
        call: Call,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _looks(monkeypatch, "unused", fail=True)
        with call(client) as (ws, _):
            ws.send_json({"type": "shown", "image": SHOT})
            _, told = _hear(ws, "looked")
        assert told[-1] == {"type": "looked"}
        assert gemini.live.sent[-1] == line("not_seen")

    def test_the_call_bar_has_the_calls_cost_and_its_thinking(
        self,
        client: TestClient,
        gemini: FakeRealtime,
        call: Call,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Each saved turn tells an operator what the call has cost so far
        - its voice and its thinking (the turns it handed off: a picture
        looked at) - for the call bar and its split on hover."""
        _looks(monkeypatch, "A chart.")
        with call(client) as (ws, _):
            ws.send_json({"type": "shown", "image": SHOT})
            _hear(ws, "looked")
            ws.send_bytes(b"\x10\x20")  # the fake plays once it hears you
            _, told = _hear(ws, "saved")
        saved = told[-1]
        assert saved["thinking"] == pytest.approx(LOOK_COST)
        assert saved["cost"] >= 0  # the call's own, priced as the turn was saved

    def test_a_dropped_call_picks_up_where_it_stopped(
        self,
        client: TestClient,
        gemini: FakeRealtime,
        call: Call,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(
            realtime_calls, "resumed", lambda conversation: "How much is left?"
        )
        with call(client) as (ws, _):
            ws.send_bytes(b"\x10\x20")  # the fake plays once it hears you
        (opening,) = gemini.live.sent
        assert "How much is left?" in opening

    def test_no_engine_on_offer_is_refused(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(chat_live, "_engine_now", _no_engine)
        with _refused(), client.websocket_connect(SOCKET) as ws:
            ws.receive_json()


@pytest.mark.parametrize(
    ("key", "per_second"), [("gpt-live", 0.05 / 60), ("gemini-live", None)]
)
async def test_the_engine_comes_with_its_rate_where_it_bills_by_time(
    async_db_session: Any,
    monkeypatch: pytest.MonkeyPatch,
    key: str,
    per_second: float | None,
) -> None:
    """The call bar ticks a call priced by the minute at the server's
    per-second rate; one priced by its tokens has none, and is priced as
    each turn is saved."""
    monkeypatch.setattr(chat_live, "get_async_session", opens(async_db_session))
    monkeypatch.setattr(settings, "VOICE_LIVE_ENGINE", key)
    await seed_engines(async_db_session)

    engine, info = await chat_live._engine_now()

    assert engine is not None and engine.key == key
    assert info is not None and info["label"] == engine.llm.title
    assert info["per_second"] == pytest.approx(per_second)


class TestABoundCall:
    """A call is a turn: bound as the mount's pages are (``bind``), owned
    by the signed-in user (``get_optional_owner_user_id``) and let through
    by the mount's ``gate``."""

    def test_it_calls_as_the_mount_binds_it(
        self,
        app: FastAPI,  # the database, set up
        gemini: FakeRealtime,
        call: Call,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The conversation it starts is the bound user's, about the bound
        subject, answered by the bound mount's voice agent, and its tools
        run as them: each event seen in their turn."""
        during: list[tuple[str | None, int | None]] = []

        async def tell(ws: Any, event: Any) -> None:
            during.append((current_subject.get(), current_owner_user_id.get()))

        async def bound() -> ChatSurface:
            return replace(OVERSEER, user="7", subject="42", voice_agent_slug="voice")

        monkeypatch.setattr(chat_live, "tell", tell)
        with call(_calls(replace(OVERSEER, bind=bound))) as (ws, _):
            ws.send_bytes(b"\x10\x20")  # the fake plays once it hears you

        built = gemini.built
        meta = built["conversation"].metadata
        assert (meta["user_id"], meta["subject"]) == ("7", "42")
        assert (built["user_id"], built["owner_user_id"]) == ("7", 7)
        assert (built["subject"], built["agent_slug"]) == ("42", "voice")
        assert during and set(during) == {("42", 7)}

    def test_a_call_the_gate_refuses_never_opens(
        self, gemini: FakeRealtime, ends: tuple[queue.Queue[str], Any]
    ) -> None:
        """Over a plan's budget, a call is refused as a typed turn is, and
        never began: no end for the mount's hook."""
        heard, on_call_end = ends

        async def spent() -> str:
            return "Today's budget is spent."

        mount = replace(OVERSEER, bind=None, gate=spent, on_call_end=on_call_end)
        with _refused() as why, _calls(mount).websocket_connect(SOCKET) as ws:
            ws.receive_json()
        assert why.value.reason == "Today's budget is spent."
        assert not hasattr(gemini, "built")
        assert heard.empty()

    def test_a_caller_the_mount_gives_no_controls_never_opens(
        self, gemini: FakeRealtime
    ) -> None:
        """No phone on their page is no call on the socket either: the
        socket refuses whom ``bind`` gives no operator controls."""

        async def customer() -> ChatSurface:
            return replace(OVERSEER, operator_controls=False)

        calls = _calls(replace(OVERSEER, bind=customer))
        with _refused(), calls.websocket_connect(SOCKET) as ws:
            ws.receive_json()
        assert not hasattr(gemini, "built")

    def test_a_caller_the_mount_lets_call_without_controls_is_put_through(
        self,
        app: FastAPI,  # the database, set up
        gemini: FakeRealtime,
        call: Call,
    ) -> None:
        """Calls are their own switch: a mount may let in a caller it gives
        no controls (a signed-out visitor), on what the install calls with;
        the engine and what the call cost stay the operator's to see."""

        async def visitor() -> ChatSurface:
            return replace(OVERSEER, user="v1", operator_controls=False, calls=True)

        with call(_calls(replace(OVERSEER, bind=visitor))) as (ws, ready):
            ws.send_bytes(b"\x10\x20")  # the fake plays once it hears you
            _, told = _hear(ws, "saved")
        assert gemini.built["user_id"] == "v1"
        assert ready["engine"] is None
        assert told[-1] == {"type": "saved"}

    @pytest.mark.parametrize(
        ("operator", "user", "owner", "offered", "target", "own"),
        [
            (False, "7", 7, ["Nova"], "gpt-live", True),
            (False, "7", 7, ["Nova"], "gemini-live", False),  # misfit falls back
            (False, "7", 7, ["Nova"], "chain", True),
            (False, "guest:a", 7, ["Nova"], "gpt-live", False),
            (True, "7", 7, ["Nova"], "gpt-live", False),
            (False, "7", None, ["Nova"], "gpt-live", False),
            (False, "7", 7, [], "gpt-live", False),
        ],
    )
    def test_a_signed_in_caller_hears_their_own_voice_unless_misfit_or_guest(
        self,
        app: FastAPI,
        gemini: FakeRealtime,
        ended: threading.Event,
        monkeypatch: pytest.MonkeyPatch,
        operator: bool,
        user: str,
        owner: int | None,
        offered: list[str],
        target: str,
        own: bool,
    ) -> None:
        from app.core.config import settings as app_settings
        from app.services.ai.domains.voice import own_voice
        from app.services.ai.models.voice import VoiceProfile

        nova = VoiceProfile(
            name="Nova", tts_provider="openai", tts_model="tts-1", voice="nova"
        )
        engines = {
            "gpt-live": SimpleNamespace(
                key="gpt-live",
                instructions=None,
                voice_instructions=None,
                steers=[],
                max_output_tokens=None,
                llm=SimpleNamespace(
                    mode="realtime",
                    model_id="gpt-live-1",
                    served_by=SimpleNamespace(slug="openai"),
                    serving_deployment=None,
                ),
            ),
            "gemini-live": ENGINE,
            "chain": SimpleNamespace(
                key="chain",
                instructions=None,
                voice_instructions=None,
                steers=[],
                max_output_tokens=None,
                llm=SimpleNamespace(
                    mode="chat",
                    model_id="qwen3.8:27b",
                    served_by=SimpleNamespace(slug="ollama"),
                    serving_deployment=None,
                ),
            ),
        }

        async def engine_now() -> tuple[Any, dict[str, Any]]:
            chosen = engines[target]
            return chosen, {"label": target}

        async def settings_for_user(
            uid: int, base: Any, *, engine: Any = None
        ) -> Any | None:
            from app.services.ai.domains.voice import call_setup, profiles

            if not base.AI_USER_VOICES or uid != 7:
                return None
            if engine is not None and call_setup.misfit(nova, engine):
                return None
            return profiles.settings_for(nova, base)

        monkeypatch.setattr(chat_live, "_engine_now", engine_now)
        monkeypatch.setattr(own_voice, "settings_for_user", settings_for_user)
        monkeypatch.setattr(app_settings, "AI_USER_VOICES", offered)
        monkeypatch.setattr(app_settings, "TTS_VOICE", "alloy")

        async def bound() -> ChatSurface:
            return replace(
                OVERSEER, user=user, operator_controls=operator, calls=True
            )

        app_ws = FastAPI()
        app_ws.include_router(
            chat_live.live_router(replace(OVERSEER, bind=bound), _let_in)
        )
        app_ws.dependency_overrides[get_optional_owner_user_id] = lambda: owner

        with TestClient(app_ws).websocket_connect(SOCKET) as ws:
            ws.receive_json()
            ws.send_bytes(b"\x10\x20")
            ws.close()
            assert ended.wait(5)

        used_voice = gemini.built["voice"]
        if own:
            assert used_voice is not app_settings
            assert used_voice.TTS_VOICE == "nova"
        else:
            assert used_voice is app_settings
            assert app_settings.TTS_VOICE == "alloy"


def test_a_call_acts_on_the_page_it_is_on(
    app: FastAPI,  # the database, set up
    gemini: FakeRealtime,
    call: Call,
) -> None:
    """A step she takes on the page reaches it at once, on a page the mount
    declares (the socket says which, as the stream's body does)."""
    gemini.live.events.insert(0, lambda: page_action("highlight", "docs"))
    mount = replace(OVERSEER, bind=None, pages={"/": LANDING})
    with call(_calls(mount), f"{SOCKET}?page=/") as (ws, _):
        ws.send_bytes(b"\x10\x20")  # the fake plays once it hears you
        _, told = _hear(ws, "page")
    assert told[-1] == {"type": "page", "action": "highlight", "target": "docs"}


class TestABoundedCall:
    """A mount may bound its calls (someone other than the operator pays
    for the minutes): a longest call, a check asked after each turn, and a
    hook once each call the gate let through is over, however it ended."""

    def test_it_wraps_up_then_ends_at_its_longest(
        self,
        app: FastAPI,  # the database, set up
        gemini: FakeRealtime,
        ends: tuple[queue.Queue[str], Any],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        heard, on_call_end = ends
        monkeypatch.setattr(chat_live, "WRAP_UP_SECONDS", 0.1)
        mount = replace(OVERSEER, bind=None, longest_call=0.3, on_call_end=on_call_end)
        with _calls(mount).websocket_connect(SOCKET) as ws:
            _, told = _hear(ws, "ended")
            assert heard.get(timeout=5) == "limit"
        assert told[-1] == {"type": "ended", "reason": chat_live_lines.TIME_UP}
        assert gemini.live.sent[-1] == line("wrap_up")  # she says it first

    def test_a_check_that_refuses_mid_call_ends_it_after_the_turn(
        self,
        app: FastAPI,  # the database, set up
        gemini: FakeRealtime,
        ends: tuple[queue.Queue[str], Any],
    ) -> None:
        heard, on_call_end = ends

        async def spent(bound: ChatSurface) -> str | None:
            return "Today's budget is spent."

        mount = replace(OVERSEER, bind=None, call_check=spent, on_call_end=on_call_end)
        with _calls(mount).websocket_connect(SOCKET) as ws:
            ws.send_bytes(b"\x10\x20")  # the fake plays once it hears you
            _, told = _hear(ws, "ended")
            assert heard.get(timeout=5) == "refused"
        kinds = [t["type"] for t in told]
        assert kinds.index("saved") < kinds.index("ended")  # the turn is kept
        assert told[-1] == {"type": "ended", "reason": "Today's budget is spent."}

    def test_the_end_hook_runs_once_for_each_call_the_gate_let_through(
        self,
        app: FastAPI,  # the database, set up
        gemini: FakeRealtime,
        ends: tuple[queue.Queue[str], Any],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Hung up, or failed as it opened: each is one end. A call the gate
        refuses never began (``test_a_call_the_gate_refuses_never_opens``)."""
        heard, on_call_end = ends
        mount = replace(OVERSEER, bind=None, on_call_end=on_call_end)
        with _calls(mount).websocket_connect(SOCKET) as ws:
            ws.receive()  # ready, or her voice
            ws.close()
            assert heard.get(timeout=5) == "page"

        monkeypatch.setattr(chat_live, "_engine_now", _no_engine)
        with (
            pytest.raises(WebSocketDisconnect),
            _calls(mount).websocket_connect(SOCKET) as ws,
        ):
            ws.receive_json()
        assert heard.get(timeout=5) == "error"
        assert heard.empty()


def test_a_phone_call_reopens_after_its_session_expires(
    app: FastAPI,
    ends: tuple[queue.Queue[str], Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When the provider ends a phone call's session on ``session_expired``,
    the socket stays open and a new session takes over on the same
    conversation without sending ``ready`` or the greeting again."""
    monkeypatch.setattr(FakeSession, "voiced", False)
    monkeypatch.setattr(chat_live, "HEARD_AFTER_ANSWER_SECONDS", 0.0)

    async def drop() -> None:
        raise ConnectionError("socket closed after limit")

    first = FakeRealtime(
        [
            PartEndEvent(
                index=0, part=SpeechPart(speaker="user", transcript="My name is Sam.")
            ),
            PartEndEvent(
                index=1, part=SpeechPart(speaker="assistant", transcript="Hi Sam.")
            ),
            RealtimeTurnCompleteEvent(),
            RealtimeSessionErrorEvent(
                message="Your session hit the maximum duration of 60 minutes.",
                code="session_expired",
            ),
            drop,
        ],
        after_text=True,
        ends=True,
    )
    second = FakeRealtime(
        [
            PartEndEvent(
                index=0, part=SpeechPart(speaker="user", transcript="Still there?")
            ),
            PartEndEvent(
                index=1, part=SpeechPart(speaker="assistant", transcript="Yes!")
            ),
            RealtimeTurnCompleteEvent(),
        ],
        after_audio=True,
    )
    waiting = [first, second]
    _plays(monkeypatch, lambda: waiting.pop(0))

    heard, on_call_end = ends
    mount = replace(OVERSEER, bind=None, on_call_end=on_call_end)
    with _calls(mount).websocket_connect(SOCKET) as ws:
        assert ws.receive_json()["type"] == "ready"
        ws.send_json({"type": "answered"})
        # Wait until the second session is wired up.
        for _ in range(100):
            if hasattr(second, "built"):
                break
            threading.Event().wait(0.01)
        kept = second.built["conversation"]
        assert kept.id == first.built["conversation"].id
        assert [m.content for m in kept.messages] == [
            "My name is Sam.",
            "Hi Sam.",
        ]
        ws.send_bytes(b"\x10\x20")
        _, told = _hear(ws, "saved")
        ws.close()
        assert heard.get(timeout=5) == "page"

    assert [t["type"] for t in told].count("ready") == 0
    assert second.live.sent == []  # greeting was not replayed
    assert second.live.audio == [b"\x10\x20"]  # caller audio reached the new session


def test_a_phone_call_still_ends_on_a_non_expiry_error(
    app: FastAPI,
    ends: tuple[queue.Queue[str], Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An error that is not a session time limit still ends the call."""
    monkeypatch.setattr(FakeSession, "voiced", False)

    async def boom() -> None:
        raise RuntimeError("provider exploded")

    broken = FakeRealtime([boom], after_text=True, ends=True)
    _plays(monkeypatch, lambda: broken)

    heard, on_call_end = ends
    mount = replace(OVERSEER, bind=None, on_call_end=on_call_end)
    with _calls(mount).websocket_connect(SOCKET) as ws:
        assert ws.receive_json()["type"] == "ready"
        assert heard.get(timeout=5) == "error"


def test_a_phone_call_stops_reopening_after_repeated_instant_expiries(
    app: FastAPI,
    ends: tuple[queue.Queue[str], Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A server that immediately expires every session does not loop forever."""
    monkeypatch.setattr(FakeSession, "voiced", False)
    expired = RealtimeSessionErrorEvent(
        message="session expired", code="session_expired"
    )
    opened: list[FakeRealtime] = []

    def another() -> FakeRealtime:
        opened.append(FakeRealtime([expired], after_text=not opened, ends=True))
        return opened[-1]

    _plays(monkeypatch, another)
    monkeypatch.setattr(realtime_calls, "HANG_UP_GRACE", 0.01)

    heard, on_call_end = ends
    mount = replace(OVERSEER, bind=None, on_call_end=on_call_end)
    with _calls(mount).websocket_connect(SOCKET) as ws:
        assert ws.receive_json()["type"] == "ready"
        assert heard.get(timeout=5) == "expired"

    assert len(opened) == 1 + realtime_calls.MAX_FAST_REOPENS


@pytest.mark.skipif(
    find_spec("app.services.auth") is None,
    reason="without auth a live call is open, as all of Overseer is",
)
def test_a_caller_who_is_not_signed_in_is_refused(app: FastAPI) -> None:
    """The socket's guard reads the session cookie: none, no call."""
    with _refused(), TestClient(app).websocket_connect(SOCKET) as ws:
        ws.receive_json()
