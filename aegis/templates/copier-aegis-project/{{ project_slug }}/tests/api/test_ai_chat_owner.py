"""The JSON chat API (``backend/api/ai/chat.py``, ``cards.py``,
``speech.py``) is a member's own: with sign-in on, whose turn, history and
cards these are comes from the session, never from a ``user_id`` the
client sends. A signed-in user naming another reaches only their own;
nobody signed in, and no guest (``auth[guest]``, a visitor, never a user),
reaches it at all."""

from collections.abc import AsyncIterator
from importlib.util import find_spec
from typing import Any

from fastapi.testclient import TestClient
import pytest

from app.components.backend.api.ai.service import ai_service
from app.services.ai.models import AIProvider, MessageRole

# Without auth there is no session to read a user from: one user without sign-in.
bearer = pytest.importorskip("tests._bearer").bearer
MEMBER = bearer("owner2@example.com")
HAS_VOICE = find_spec("app.components.backend.api.ai.speech") is not None
HAS_CARDS = find_spec("app.services.ai.domains.chat.cards") is not None


async def _kept(user_id: str, said: str) -> str:
    """A conversation ``user_id`` said ``said`` in, kept: its id."""
    conversation = await ai_service.conversation_manager.create_conversation(
        provider=AIProvider.OLLAMA, model="m", user_id=user_id
    )
    conversation.add_message(MessageRole.USER, said)
    await ai_service.conversation_manager.save_conversation(conversation)
    return conversation.id


async def test_a_member_reads_their_own_conversations_and_nobody_elses(
    async_client_with_db: TestClient,
) -> None:
    """Listed or asked for by id, whoever the client says they are."""
    mine, theirs = await _kept("2", "my question"), await _kept("7", "their question")
    url = "/api/v1/ai/conversations"

    def read(path: str) -> Any:
        return async_client_with_db.get(path, params={"user_id": "7"}, headers=MEMBER)

    listed = [row["id"] for row in read(url).json()]
    assert mine in listed and theirs not in listed
    assert "my question" in read(f"{url}/{mine}").text
    refused = read(f"{url}/{theirs}")
    assert refused.status_code == 404
    assert "their question" not in refused.text


TURNS: list[tuple[str, dict[str, Any]]] = [
    ("chat", {"url": "/api/v1/ai/chat", "json": {"message": "hi", "user_id": "7"}}),
    (
        "stream_chat",
        {"url": "/api/v1/ai/chat/stream", "json": {"message": "hi", "user_id": "7"}},
    ),
]
if HAS_VOICE:
    TURNS.append(
        (
            "voice_chat",
            {
                "url": "/api/v1/ai/voice-chat",
                "params": {"user_id": "7"},
                "files": {"audio": ("a.webm", b"x", "audio/webm")},
            },
        )
    )


@pytest.mark.parametrize(("turn", "request_kwargs"), TURNS)
def test_a_turn_is_the_callers_own(
    async_client_with_db: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    turn: str,
    request_kwargs: dict[str, Any],
) -> None:
    asked: list[str] = []

    async def nothing() -> AsyncIterator[Any]:
        return
        yield

    def record(**kwargs: Any) -> Any:
        """Who the turn is for; the turn itself is not run here."""
        asked.append(kwargs["user_id"])
        return nothing()

    monkeypatch.setattr(ai_service, turn, record)
    async_client_with_db.post(headers=MEMBER, **request_kwargs)
    assert asked == ["2"]


@pytest.mark.skipif(not HAS_CARDS, reason="cards are rows")
@pytest.mark.parametrize(("owner", "status"), [("2", 200), ("7", 404)])
async def test_a_card_is_read_by_whoever_it_was_drawn_for(
    async_client_with_db: TestClient, owner: str, status: int
) -> None:
    from tests.services.ai._cards import kept_card

    payload = {"title": "T", "measure": "M", "rows": []}
    card_id = await kept_card(await _kept(owner, "draw it"), "trend", payload)
    response = async_client_with_db.get(
        f"/api/v1/ai/cards/{card_id}", params={"user_id": "7"}, headers=MEMBER
    )
    assert response.status_code == status, response.text


# Hearing and speech are paid per use, as a model's answer is.
PAID = [request for _, request in TURNS]
if HAS_VOICE:
    PAID += [
        {"url": "/api/v1/ai/transcribe", "json": {}},
        {"url": "/api/v1/ai/synthesize", "json": {}},
    ]


@pytest.mark.parametrize(
    "guest",
    [
        False,
        pytest.param(
            True,
            marks=pytest.mark.skipif(
                find_spec("app.services.auth.domains.sessions.guest") is None,
                reason="guest sign-in is auth[guest]",
            ),
        ),
    ],
)
@pytest.mark.parametrize("request_kwargs", PAID, ids=lambda request: request["url"])
def test_nobody_signed_in_and_no_guest_is_answered_here(
    async_client_with_db: TestClient, guest: bool, request_kwargs: dict[str, Any]
) -> None:
    """No session, no turn: it is paid for, and some member's. A guest is a
    visitor of the chat mounts that take guests (``guest_chat.for_visitors``),
    with their budget: never of this API, where it would name any agent and
    spend from no budget."""
    from app.core.visitor import GUEST_EMAIL

    headers = bearer(GUEST_EMAIL) if guest else {}
    response = async_client_with_db.post(headers=headers, **request_kwargs)
    assert response.status_code == 401, response.text
