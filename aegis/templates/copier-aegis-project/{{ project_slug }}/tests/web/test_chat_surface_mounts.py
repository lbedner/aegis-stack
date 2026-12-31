"""An app's own mount of the chat surface: who it serves and what about
are decided per request (``bind``: the signed-in user, the active
project), never by the browser; a turn may be refused before the model
(``gate``); and every turn streams through the mount's own route into the
one AI service."""

from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime
import json
from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
import pytest

from app.components.backend.api.ai.service import ai_service
from app.components.web_frontend import chat_surface
from app.components.web_frontend.chat_surface import ChatSurface
from app.components.web_frontend.rendering import templates
from app.components.web_frontend.routes.partials.chat_surface import (
    chat_router,
    live_sockets,
)
from app.services.shared.deps import get_optional_owner_user_id
from app.services.ai.models import (
    AIProvider,
    Conversation,
    ConversationMessage,
    MessageRole,
    StreamingMessage,
)
from app.services.ai.domains.chat.attachments import MAX_ATTACHMENT_BYTES, composer
from app.services.ai.domains.chat.page_actions import page_action
from tests._pages import LANDING
from tests.web.dom import none, one

MOUNT = ChatSurface(path="/chat", user="", surface="metrics", agent_slug="illiana")


def _conversation(conversation_id: str, user: str, subject: str) -> Conversation:
    return Conversation(
        id=conversation_id,
        provider=AIProvider.OLLAMA,
        model="m",
        metadata={"user_id": user, "surface": "metrics", "subject": subject},
        messages=[
            ConversationMessage(
                id="q1", role=MessageRole.USER, content=f"about {subject}?"
            ),
            ConversationMessage(id="a1", role=MessageRole.ASSISTANT, content="Yes."),
        ],
    )


STORED = {
    c.id: c
    for c in (
        _conversation("mine", "7", "3"),
        _conversation("other-project", "7", "4"),
        _conversation("other-user", "8", "3"),
    )
}


async def bind(request: Request) -> ChatSurface:
    """The signed-in user and the active project, as an app's own
    dependencies would say them (here, headers)."""
    return replace(
        MOUNT, user=request.headers["x-user"], subject=request.headers["x-project"]
    )


async def gate(request: Request) -> str | None:
    return "Over today's limit." if request.headers.get("x-spent") else None


async def allow() -> None:
    return None


@pytest.fixture
def turns(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Every turn the AI service is asked to run, by its arguments."""
    asked: list[dict[str, Any]] = []

    async def stream_chat(**kwargs: Any) -> AsyncIterator[StreamingMessage]:
        asked.append(kwargs)
        yield StreamingMessage(
            content="Up 8%.",
            is_final=True,
            is_delta=False,
            message_id="a2",
            conversation_id="mine",
            timestamp=datetime.now(UTC),
        )

    async def get_conversation(
        conversation_id: str, user_id: str | None = None
    ) -> Conversation | None:
        found = STORED.get(conversation_id)
        owned = found and user_id in (None, found.metadata.get("user_id"))
        return found if owned else None

    async def list_conversations(
        user_id: str, surface: str | None = None, subject: str | None = None
    ) -> list[Conversation]:
        return [
            c
            for c in STORED.values()
            if (c.metadata["user_id"], c.metadata["subject"]) == (user_id, subject)
        ]

    async def assistant_name(chat: ChatSurface, session: object = None) -> str:
        return "Illiana"

    monkeypatch.setattr(ai_service, "stream_chat", stream_chat)
    monkeypatch.setattr(ai_service, "get_conversation", get_conversation)
    monkeypatch.setattr(ai_service, "list_conversations", list_conversations)
    monkeypatch.setattr(chat_surface, "assistant_name", assistant_name)
    return asked


@pytest.fixture
def client(turns: list[dict[str, Any]]) -> TestClient:
    # An app of its own: the shared one is session-wide, and a router
    # included there outlives the test.
    app = FastAPI()
    app.include_router(chat_router(replace(MOUNT, bind=bind, gate=gate), allow))
    return TestClient(app, headers={"x-user": "7", "x-project": "3"})


def _events(body: str) -> list[str]:
    return [b.split("\n")[0].removeprefix("event: ") for b in body.split("\n\n") if b]


def test_the_surface_opens_on_the_requests_own_conversations(
    client: TestClient,
) -> None:
    html = client.get("/chat/drawer").text
    assert "about 3?" in html
    assert one(html, "[name=conversation_id]").get("value") == "mine"
    # The page names only where it is: the turn's scope is not the
    # browser's to send.
    assert json.loads(one(html, "[data-chat]").get("data-chat")) == {
        "path": "/chat",
        "composer": composer(),
    }


def test_a_turn_runs_as_the_mount_says_whatever_the_body_claims(
    client: TestClient, turns: list[dict[str, Any]]
) -> None:
    body = {"message": "downloads?", "user_id": "8", "surface": "overseer"}
    response = client.post("/chat/stream", json=body)

    assert _events(response.text) == ["connect", "final", "complete"]
    (turn,) = turns
    assert (turn["user_id"], turn["subject"]) == ("7", "3")
    assert (turn["surface"], turn["agent_slug"]) == ("metrics", "illiana")


def test_a_turn_read_out_is_heard(
    client: TestClient, turns: list[dict[str, Any]]
) -> None:
    """The client says it reads the answer out (``ChatTurn.heard``), as it
    plays it; a turn that does not say is written, at the typed length."""
    client.post("/chat/stream", json={"message": "downloads?", "heard": True})
    client.post("/chat/stream", json={"message": "downloads?"})

    assert [turn["heard"] for turn in turns] == [True, False]
    # The page shows a card under the answer it plays (``card_stage``).
    assert all(turn["shown"] for turn in turns)


@pytest.mark.parametrize(
    ("operator", "user", "owner", "own"),
    [
        (False, "7", 7, True),
        (True, "7", 7, False),
        (False, "guest:a", 7, False),  # signed in, to the account guests share
        (False, "7", None, False),
    ],
)
def test_only_a_signed_in_user_of_the_app_answers_on_a_model_of_their_own(
    turns: list[dict[str, Any]], operator: bool, user: str, owner: int | None, own: bool
) -> None:
    async def bound() -> ChatSurface:
        return replace(MOUNT, user=user, operator_controls=operator)

    app = FastAPI()
    app.include_router(chat_router(replace(MOUNT, bind=bound), allow))
    app.dependency_overrides[get_optional_owner_user_id] = lambda: owner
    client = TestClient(app)

    client.post("/chat/stream", json={"message": "downloads?"})

    assert [turn["own_model"] for turn in turns] == [own]


@pytest.mark.skipif(
    not (chat_surface.HAS_VOICE and chat_surface.PERSISTED),
    reason="per-user voice requires voice and a database",
)
@pytest.mark.parametrize(
    ("operator", "user", "owner", "offered", "expected_voice"),
    [
        (False, "7", 7, ["Nova"], "nova"),
        (True, "7", 7, ["Nova"], "install"),
        (False, "guest:a", 7, ["Nova"], "install"),
        (False, "7", None, ["Nova"], "install"),
        (False, "7", 7, [], "install"),
    ],
)
def test_only_a_signed_in_user_of_the_app_hears_a_voice_of_their_own(
    turns: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    operator: bool,
    user: str,
    owner: int | None,
    offered: list[str],
    expected_voice: str,
) -> None:
    from app.core.config import settings as app_settings
    from app.services.ai.models.voice import VoiceProfile
    from app.services.ai.service import own_voice, profiles

    nova = VoiceProfile(
        name="Nova", tts_provider="openai", tts_model="tts-1", voice="nova"
    )
    heard: list[str] = []

    async def settings_for_user(
        uid: int, base: Any, *, engine: Any = None
    ) -> Any | None:
        if not base.AI_USER_VOICES or uid != 7:
            return None
        return profiles.settings_for(nova, base)

    async def fake_synthesize(text: str, voice: Any = None) -> Any:
        heard.append(voice.TTS_VOICE if voice is not None else "install")
        return SimpleNamespace(audio=b"WAV", media_type="audio/wav")

    async def fake_conversation(
        conversation_id: str, user_id: str | None = None
    ) -> Conversation | None:
        return _conversation(conversation_id, user_id or user, "3")

    monkeypatch.setattr(ai_service, "get_conversation", fake_conversation)
    monkeypatch.setattr(own_voice, "settings_for_user", settings_for_user)
    monkeypatch.setattr(chat_surface, "synthesize", fake_synthesize)
    monkeypatch.setattr(app_settings, "AI_USER_VOICES", offered)
    monkeypatch.setattr(app_settings, "TTS_VOICE", "alloy")

    async def bound() -> ChatSurface:
        return replace(MOUNT, user=user, subject="3", operator_controls=operator)

    app = FastAPI()
    app.include_router(chat_router(replace(MOUNT, bind=bound), allow))
    app.dependency_overrides[get_optional_owner_user_id] = lambda: owner
    client = TestClient(app)

    assert client.get("/chat/speech/say", params={"text": "Hello."}).status_code == 200
    assert client.get("/chat/messages/mine/a1/speech").status_code == 200
    assert heard == [expected_voice, expected_voice]
    assert app_settings.TTS_VOICE == "alloy"


@pytest.mark.skipif(
    not (chat_surface.HAS_VOICE and chat_surface.PERSISTED),
    reason="per-user voice requires voice and a database",
)
@pytest.mark.asyncio
async def test_two_users_reading_aloud_at_once_keep_their_own_voice(
    turns: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio
    from httpx import ASGITransport, AsyncClient
    from app.core.config import settings as app_settings
    from app.services.ai.domains.voice.tts.service import TTSService
    from app.services.ai.models.voice import VoiceProfile
    from app.services.ai.service import AudioFormat, SpeechResult, own_voice, profiles

    choices = {
        7: VoiceProfile(
            name="Nova", tts_provider="openai", tts_model="tts-1", voice="nova"
        ),
        8: VoiceProfile(
            name="Kore",
            tts_provider="gemini",
            tts_model="gemini-3.8-flash-tts",
            voice="Kore",
        ),
    }

    async def settings_for_user(
        uid: int, base: Any, *, engine: Any = None
    ) -> Any | None:
        return profiles.settings_for(choices[uid], base) if uid in choices else None

    class _FakeProvider:
        def __init__(self, provider: Any, voice: str) -> None:
            self.provider_type = provider
            self._voice = voice

        async def synthesize(self, request: Any) -> SpeechResult:
            await asyncio.sleep(0.01)
            return SpeechResult(
                audio=f"{self._voice}:{request.text}".encode(),
                format=AudioFormat.WAV,
                provider=self.provider_type,
            )

    def fake_provider(*, provider: Any, voice: str, **_: Any) -> _FakeProvider:
        return _FakeProvider(provider, voice)

    monkeypatch.setattr(own_voice, "settings_for_user", settings_for_user)
    monkeypatch.setattr(
        "app.services.ai.domains.voice.tts.service.get_tts_provider", fake_provider
    )
    monkeypatch.setattr(
        TTSService, "_record_usage", lambda *_, **__: asyncio.sleep(0)
    )
    monkeypatch.setattr(app_settings, "AI_USER_VOICES", ["Nova", "Kore"])
    monkeypatch.setattr(app_settings, "TTS_VOICE", "alloy")

    async def bound(request: Request) -> ChatSurface:
        return replace(
            MOUNT, user=request.headers["x-user"], operator_controls=False
        )

    async def owner(request: Request) -> int:
        return int(request.headers["x-user"])

    app = FastAPI()
    app.include_router(chat_router(replace(MOUNT, bind=bound), allow))
    app.dependency_overrides[get_optional_owner_user_id] = owner

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        r7, r8 = await asyncio.gather(
            client.get(
                "/chat/speech/say",
                params={"text": "Hi seven."},
                headers={"x-user": "7"},
            ),
            client.get(
                "/chat/speech/say",
                params={"text": "Hi eight."},
                headers={"x-user": "8"},
            ),
        )

    assert r7.content == b"nova:Hi seven."
    assert r8.content == b"Kore:Hi eight."
    assert app_settings.TTS_VOICE == "alloy"


def test_a_turn_continues_only_the_mounts_own_conversation(
    client: TestClient, turns: list[dict[str, Any]]
) -> None:
    for other in ("other-project", "other-user", "missing"):
        body = {"message": "and now?", "conversation_id": other}
        assert client.post("/chat/stream", json=body).status_code == 404
    assert turns == []
    body = {"message": "and now?", "conversation_id": "mine"}
    assert client.post("/chat/stream", json=body).status_code == 200


def test_a_gated_turn_is_refused_before_the_model(
    client: TestClient, turns: list[dict[str, Any]]
) -> None:
    response = client.post(
        "/chat/stream", json={"message": "q"}, headers={"x-spent": "1"}
    )
    assert response.text == 'event: error\ndata: {"error": "Over today\'s limit."}\n\n'
    assert turns == []


@pytest.mark.skipif(not chat_surface.PERSISTED, reason="no paste index without one")
def test_a_paste_is_kept_only_past_the_gate_and_within_the_cap(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The composer's paste is a write like a turn: the mount's gate
    refuses it first, and no paste is larger than a file a turn takes."""
    from app.components.web_frontend.routes.partials import chat_pastes

    kept: list[str] = []

    async def store_paste(_db: object, user_id: str, text: str) -> object:
        kept.append(text)
        return SimpleNamespace(marker="[pasted text #ab12cd34]")

    monkeypatch.setattr(chat_pastes, "store_paste", store_paste)
    refused = client.post(
        "/chat/pastes", data={"text": "a page"}, headers={"x-spent": "1"}
    )
    assert refused.status_code == 403
    assert refused.json() == {"error": "Over today's limit."}
    too_big = "x" * (MAX_ATTACHMENT_BYTES + 1)
    assert client.post("/chat/pastes", data={"text": too_big}).status_code == 413
    assert kept == []
    assert client.post("/chat/pastes", data={"text": "a page"}).status_code == 200
    assert kept == ["a page"]
    # As the composer sends it (multipart), larger than Starlette's own 1 MB.
    book = "x" * (2 * 1024 * 1024)
    assert client.post("/chat/pastes", files={"text": (None, book)}).is_success
    assert kept == ["a page", book]
    over = client.post("/chat/pastes", files={"text": (None, too_big)})
    assert over.status_code == 413


def test_another_users_or_projects_conversation_is_absent(client: TestClient) -> None:
    assert client.get("/chat/conversations/mine").status_code == 200
    assert client.get("/chat/conversations/other-project").status_code == 404
    assert client.get("/chat/conversations/other-user").status_code == 404
    assert client.get("/chat/messages/other-user/a1").status_code == 404


def test_a_mount_for_an_apps_users_has_no_operator_controls(
    turns: list[dict[str, Any]],
) -> None:
    """The model and voice chips set what the whole install answers with.
    A mount for an app's own users turns them off, and then neither the
    chips, their routes nor (unless it says so, ``calls``) the call exist.
    Speaking a turn and hearing one stay."""
    closed = replace(MOUNT, operator_controls=False)

    async def bind_closed(request: Request) -> ChatSurface:
        return replace(closed, user=request.headers["x-user"])

    app = FastAPI()
    app.include_router(chat_router(replace(closed, bind=bind_closed), allow))
    client = TestClient(app, headers={"x-user": "7", "x-project": "3"})

    drawer = client.get("/chat/drawer").text
    for absent in ('id="chat-model"', 'id="chat-voice"', 'id="chat-live"'):
        assert absent not in drawer
    assert client.get("/chat/models").status_code == 404
    assert client.post("/chat/models", data={"model_id": "m"}).status_code == 404
    assert client.get("/chat/voices").status_code == 404
    assert client.post("/chat/voices").status_code in (404, 405)
    if chat_surface.HAS_VOICE:
        assert 'id="chat-mic"' in drawer


def test_a_mount_may_take_calls_without_the_operator_controls(
    turns: list[dict[str, Any]],
) -> None:
    """Calls are their own switch: a mount for signed-out visitors keeps the
    model and voice chips (what the whole install answers with) out and
    still offers the phone, which calls on what the install calls with."""
    calling = replace(MOUNT, operator_controls=False, calls=True)

    async def bind_calling(request: Request) -> ChatSurface:
        return replace(calling, user=request.headers["x-user"])

    app = FastAPI()
    app.include_router(chat_router(replace(calling, bind=bind_calling), allow))
    client = TestClient(app, headers={"x-user": "7", "x-project": "3"})

    drawer = client.get("/chat/drawer").text
    assert 'id="chat-model"' not in drawer and 'id="chat-voice"' not in drawer
    assert client.get("/chat/voices").status_code == 404
    if chat_surface.HAS_CALLS:
        assert 'id="chat-live"' in drawer
        # The engine and its cost are the operator's to see.
        assert "data-call-engine" not in drawer and "data-call-cost" not in drawer
    else:
        assert 'id="chat-live"' not in drawer
        assert client.get("/chat/stage").status_code == 404


def test_a_mount_speaks_where_voice_is_installed_unless_it_says_not() -> None:
    assert chat_surface.speaks(MOUNT) is chat_surface.HAS_VOICE
    assert chat_surface.speaks(replace(MOUNT, speech=False)) is False


def test_a_mount_may_leave_speech_out(turns: list[dict[str, Any]]) -> None:
    """Hearing a turn and saying one are paid per use: a mount whose users
    spend from a budget that does not count them leaves both out
    (``speech``), the microphone, read-aloud and their routes."""
    quiet = replace(MOUNT, speech=False)

    async def bind_quiet(request: Request) -> ChatSurface:
        return replace(quiet, user=request.headers["x-user"], subject="3")

    app = FastAPI()
    app.include_router(chat_router(replace(quiet, bind=bind_quiet), allow))
    client = TestClient(app, headers={"x-user": "7", "x-project": "3"})

    drawer = client.get("/chat/drawer").text
    assert "Yes." in drawer
    assert 'id="chat-mic"' not in drawer and "/speech" not in drawer
    assert client.get("/chat/speech/say", params={"text": "hi"}).status_code == 404
    assert client.post("/chat/speech/transcripts").status_code in (404, 405)


def test_a_mount_whose_agent_only_reads_has_no_approvals() -> None:
    """The queue of proposed changes waiting on someone is a click away,
    unless the mount says its agent proposes none (``approvals``)."""
    waiting = "/partials/changes" if chat_surface.PERSISTED else None
    assert chat_surface.approvals_url(MOUNT) == waiting
    assert chat_surface.approvals_url(replace(MOUNT, approvals=False)) is None


@pytest.mark.skipif(not chat_surface.HAS_VOICE, reason="no voice, no quiet to count")
def test_a_mount_may_count_the_quiet_on_a_call_its_own_way(
    turns: list[dict[str, Any]],
) -> None:
    """How long a call may go quiet before she checks in is the voice
    profile's, install-wide, unless the mount says (``idle_seconds``)."""
    app = FastAPI()
    app.include_router(chat_router(replace(MOUNT, idle_seconds=20), allow))
    drawer = TestClient(app, headers={"x-user": "7"}).get("/chat/drawer").text
    assert json.loads(one(drawer, "#chat-mic").get("data-voice"))["idle"] == 20


@pytest.mark.skipif(not chat_surface.HAS_VOICE, reason="no voice, no mic")
@pytest.mark.parametrize(
    ("reply", "heard"), [("live", True), ("answer", True), ("text", False)]
)
def test_the_mic_is_told_whether_its_answer_is_heard(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, reply: str, heard: bool
) -> None:
    """Which replies are read out is the server's (``voice_settings.HEARD``):
    "text" only writes the answer, the mic dictating."""
    from app.core.config import settings

    monkeypatch.setattr(settings, "VOICE_REPLY", reply)
    drawer = client.get("/chat/drawer").text

    told = json.loads(one(drawer, "#chat-mic").get("data-voice"))
    assert (told["reply"], told["heard"]) == (reply, heard)


@pytest.mark.skipif(not chat_surface.HAS_CALLS, reason="this install holds no calls")
def test_a_mount_that_takes_calls_but_does_not_speak_still_runs_its_calls(
    turns: list[dict[str, Any]],
) -> None:
    """Calls are their own switch from speech: the phone still carries how
    the call counts its quiet, and the page can say the microphone is
    blocked, with no microphone of its own for a spoken turn."""
    quiet = replace(MOUNT, calls=True, speech=False, idle_seconds=20)
    app = FastAPI()
    app.include_router(chat_router(quiet, allow))
    drawer = TestClient(app, headers={"x-user": "7"}).get("/chat/drawer").text
    assert json.loads(one(drawer, "#chat-live").get("data-voice"))["idle"] == 20
    one(drawer, '#chat-mic-states [data-state="denied"]')
    none(drawer, "#chat-mic")


def test_a_bound_mount_gives_its_operators_the_controls_and_no_one_else(
    turns: list[dict[str, Any]],
) -> None:
    """``bind`` decides per request: an operator's request gets the model
    and voice chips and their routes and the live call, anyone else's
    none of them (a call binds as the page does: ``chat_live``)."""

    async def bind_by_role(request: Request) -> ChatSurface:
        return replace(
            bound,
            user=request.headers["x-user"],
            operator_controls=request.headers.get("x-operator") == "yes",
        )

    bound = replace(MOUNT, bind=bind_by_role)
    app = FastAPI()
    app.include_router(chat_router(bound, allow))
    operator = TestClient(app, headers={"x-user": "1", "x-operator": "yes"})
    customer = TestClient(app, headers={"x-user": "7"})

    if chat_surface.PERSISTED:  # the model catalog is rows
        assert 'id="chat-model"' in operator.get("/chat/drawer").text
        assert operator.get("/chat/models").status_code == 200
    drawer = customer.get("/chat/drawer").text
    assert 'id="chat-model"' not in drawer and 'id="chat-voice"' not in drawer
    assert customer.get("/chat/models").status_code == 404
    assert customer.post("/chat/models", data={"model_id": "m"}).status_code == 404
    if chat_surface.HAS_VOICE:
        assert 'id="chat-voice"' in operator.get("/chat/drawer").text
        assert customer.get("/chat/voices").status_code == 404
        assert 'id="chat-live"' not in customer.get("/chat/drawer").text
    calls = 'id="chat-live"' in operator.get("/chat/drawer").text
    assert calls is chat_surface.HAS_CALLS


def test_a_turn_acts_on_the_page_the_chat_says_it_is_on(
    turns: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """What the agent does to the page reaches it as the turn streams, on
    a page the mount declares; elsewhere it has no page to act on."""

    async def stream_chat(**kwargs: Any) -> AsyncIterator[StreamingMessage]:
        await page_action("highlight", "docs")
        yield StreamingMessage(
            content="There.",
            is_final=True,
            is_delta=False,
            message_id="a2",
            conversation_id="mine",
            timestamp=datetime.now(UTC),
        )

    monkeypatch.setattr(ai_service, "stream_chat", stream_chat)
    app = FastAPI()
    app.include_router(chat_router(replace(MOUNT, pages={"/": LANDING}), allow))
    client = TestClient(app, headers={"x-user": "7"})

    def turn(page: str) -> str:
        return client.post("/chat/stream", json={"message": "?", "page": page}).text

    on_it = turn("/")
    assert 'event: page\ndata: {"action": "highlight", "target": "docs"}' in on_it
    assert _events(on_it).index("page") < _events(on_it).index("final")
    assert "event: page" not in turn("/pricing")


def test_a_pages_markup_takes_its_targets_from_the_declaration() -> None:
    source = (
        '{% from "components/macros/chat.html" import page_target %}'
        "<section {{ page_target(page, part) }}></section>"
    )
    html = templates.env.from_string(source).render(page=LANDING, part="docs")
    section = one(html, "section")
    assert section.get("id") == "docs"
    assert section.get("data-page-target") is not None
    with pytest.raises(KeyError):
        templates.env.from_string(source).render(page=LANDING, part="pricing")


def test_a_mount_takes_its_calls_on_its_own_socket() -> None:
    """Under the mount's path, outside its page guard (a socket has no
    request for one to read): the call's own guard runs instead."""
    sockets = live_sockets(MOUNT, allow)
    if not chat_surface.HAS_CALLS:
        assert sockets is None
        return
    assert sockets is not None
    assert [route.path for route in sockets.routes] == ["/chat/live/ws"]


def test_an_install_that_holds_no_calls_has_no_socket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(chat_surface, "HAS_CALLS", False)
    assert live_sockets(MOUNT, allow) is None


def test_only_a_mount_that_says_so_offers_to_build_a_stack(
    turns: list[dict[str, Any]],
) -> None:
    """Building a stack on the stage is Overseer's: an app's own chat, an
    operator's included, leaves the button out."""
    if not chat_surface.HAS_CALLS:
        pytest.skip("the button sits with the calls")
    for builds, count in ((False, 0), (True, 1)):
        app = FastAPI()
        app.include_router(chat_router(replace(MOUNT, builds_stacks=builds), allow))
        client = TestClient(app, headers={"x-user": "7"})
        drawer = client.get("/chat/drawer").text
        # Typing the stage's address opens it on no more than the button does.
        stage = one(client.get("/chat/stage?opening=build").text, "#chat-stage")
        assert stage.get("data-opening") == ("build" if builds else None)
        if count:
            one(drawer, "[data-build-stack]")
        else:
            none(drawer, "[data-build-stack]")
