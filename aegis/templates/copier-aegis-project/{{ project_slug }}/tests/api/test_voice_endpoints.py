"""Tests for voice API endpoints."""

from collections.abc import Iterator
from typing import Any, Self
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.core.config import settings
from app.core.speech_server import SpeechServerError
from app.services.ai.domains.voice import (
    AudioFormat,
    OpenAIVoice,
    SpeechResult,
    STTProvider,
    TTSProvider,
    get_stt_models,
    get_tts_models,
    get_tts_voices,
)
from app.services.ai.domains.voice.models import (
    CannotRunError,
    TranscriptionResult,
    VoiceChatResponse,
)
from app.services.ai.domains.voice.tts.config import get_tts_config
from app.services.shared.deps import get_admin_reader
from tests._audit import as_admin
from tests._voice_errors import AnsweredError

VOICE = "/api/v1/voice"
CATALOG = f"{VOICE}/catalog"
IN_USE = {
    "tts_provider": "openai",
    "tts_model": "tts-1-hd",
    "tts_voice": "nova",
    "tts_speed": 1.2,
    "stt_provider": "groq_whisper",
    "stt_model": "whisper-large-v3",
    "stt_language": "en",
}


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    """The app as it answers an admin's reads before its startup has run."""
    app.dependency_overrides[get_admin_reader] = lambda: None
    return TestClient(app)


@pytest.fixture
def in_use(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in IN_USE.items():
        monkeypatch.setattr(settings, name.upper(), value)


@pytest.fixture
def speaker() -> Iterator[MagicMock]:
    """What every route that speaks makes its service with: an MP3, whatever
    it is asked."""
    made = MagicMock()
    made.return_value.synthesize = AsyncMock(
        return_value=SpeechResult(
            audio=b"ID3", format=AudioFormat.MP3, provider=TTSProvider.OPENAI
        )
    )
    with (
        patch("app.components.backend.api.voice.router.TTSService", made),
        patch("app.components.backend.api.ai.speech.TTSService", made),
    ):
        yield made


class TestCatalog:
    @pytest.mark.parametrize(
        ("kind", "keyed"),
        [
            ("tts", {"openai": "OPENAI_API_KEY", "gemini": "GOOGLE_API_KEY"}),
            (
                "stt",
                {"openai_whisper": "OPENAI_API_KEY", "groq_whisper": "GROQ_API_KEY"},
            ),
        ],
    )
    def test_each_provider_says_what_it_needs_to_run(
        self, client: TestClient, kind: str, keyed: dict[str, str]
    ) -> None:
        response = client.get(f"{CATALOG}/{kind}/providers")

        assert response.status_code == 200
        for provider in response.json():
            assert provider["type"] == kind
            assert provider["name"] and provider["description"]
            assert provider["requires_api_key"] is (provider["id"] in keyed)
            assert provider["is_local"] is (provider["id"] not in keyed)
            assert provider["api_key_env_var"] == keyed.get(provider["id"])
        assert keyed.keys() <= {provider["id"] for provider in response.json()}

    @pytest.mark.parametrize(
        ("path", "fields"),
        [
            ("tts/openai/models", {"quality", "supports_streaming"}),
            ("stt/openai_whisper/models", {"quality", "supports_streaming"}),
            ("stt/groq_whisper/models", {"quality", "supports_streaming"}),
            ("tts/openai/voices", {"model_ids", "description", "preview_text"}),
        ],
    )
    def test_a_provider_lists_its_own_and_no_others(
        self, client: TestClient, path: str, fields: set[str]
    ) -> None:
        response = client.get(f"{CATALOG}/{path}")

        assert response.status_code == 200
        assert {row["provider_id"] for row in response.json()} == {path.split("/")[1]}
        for row in response.json():
            assert {"id", "name"} | fields <= row.keys()

    def test_a_voice_says_its_name_and_what_speaks_it(self, client: TestClient) -> None:
        voices = client.get(f"{CATALOG}/tts/openai/voices").json()

        [alloy] = [voice for voice in voices if voice["id"] == "alloy"]
        assert alloy["name"] == "Alloy"
        assert "tts-1" in alloy["model_ids"]

    @pytest.mark.parametrize(
        "path", ["tts/{}/models", "tts/{}/voices", "stt/{}/models"]
    )
    def test_a_provider_there_is_not_is_answered_with_those_there_are(
        self, client: TestClient, path: str
    ) -> None:
        response = client.get(f"{CATALOG}/{path.format('nobody')}")

        assert response.status_code == 404
        detail = response.json()["detail"]
        assert "provider not found: nobody" in detail
        assert "Available: openai" in detail

    @pytest.mark.usefixtures("in_use")
    def test_the_summary_counts_it_beside_what_is_in_use(
        self, client: TestClient
    ) -> None:
        response = client.get(f"{CATALOG}/summary")

        assert response.status_code == 200
        tts, stt = response.json()["tts"], response.json()["stt"]
        assert tts.pop("providers") == [p.value for p in TTSProvider]
        assert stt.pop("providers") == [p.value for p in STTProvider]
        assert tts == {
            "provider_count": len(TTSProvider),
            "model_count": len(get_tts_models()),
            "voice_count": len(get_tts_voices()),
        }
        assert stt == {
            "provider_count": len(STTProvider),
            "model_count": len(get_stt_models()),
        }
        assert response.json()["current_config"] == IN_USE


@pytest.mark.usefixtures("in_use")
def test_the_settings_are_the_voice_in_use(client: TestClient) -> None:
    response = client.get(f"{VOICE}/settings")

    assert response.status_code == 200
    assert response.json() == IN_USE


class TestVoicePreview:
    """A voice heard before it is picked."""

    @pytest.mark.parametrize(
        ("method", "path", "sent", "voice", "line"),
        [
            ("GET", "/alloy", {}, "alloy", "Hello, I'm Alloy."),
            ("GET", "/alloy", {"params": {"text": "Hi"}}, "alloy", "Hi"),
            # A form that picks the voice sends it as a field, as it sends
            # the line (the Overseer's say-a-line bar).
            ("GET", "", {"params": {"voice_id": "alloy", "text": "Hi"}}, "alloy", "Hi"),
            ("POST", "", {"json": {"voice_id": "echo"}}, "echo", "Hello, I'm Echo."),
            ("POST", "", {"json": {"voice_id": "echo", "text": "Hi"}}, "echo", "Hi"),
        ],
    )
    def test_the_voice_picked_says_the_line_given_else_its_own(
        self,
        client: TestClient,
        speaker: MagicMock,
        method: str,
        path: str,
        sent: dict[str, Any],
        voice: str,
        line: str,
    ) -> None:
        response = client.request(method, f"{VOICE}/preview{path}", **sent)

        assert response.status_code == 200, response.text
        assert response.content == b"ID3"
        assert response.headers["content-type"] == "audio/mpeg"
        assert f"{voice}_preview.mp3" in response.headers["content-disposition"]
        assert speaker.call_args.args[0].TTS_VOICE == voice
        said = speaker.return_value.synthesize.call_args.args[0]
        assert said.voice == voice
        assert said.text.startswith(line)

    def test_a_voice_plays_on_a_model_that_speaks_it(
        self, client: TestClient, speaker: MagicMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Whatever model is in use: tts-1 knows nine of OpenAI's voices,
        and none of Gemini's. The audio is served as what it is."""
        monkeypatch.setattr(settings, "TTS_MODEL", "tts-1")
        speaker.return_value.synthesize.return_value = SpeechResult(
            audio=b"RIFF", format=AudioFormat.WAV, provider=TTSProvider.GEMINI
        )

        for voice, model in (
            ("marin", "gpt-realtime-2.1-mini"),
            ("alloy", "tts-1"),
            ("Kore", "gemini-3.8-flash-tts"),
        ):
            response = client.get(f"{VOICE}/preview/{voice}")
            used = get_tts_config(speaker.call_args.args[0])
            assert (used.get_voice(), used.get_model()) == (voice, model)

        assert response.headers["content-type"] == "audio/wav"

    def test_a_voice_there_is_not_is_not_found(self, client: TestClient) -> None:
        response = client.get(f"{VOICE}/preview/invalid_voice_id")

        assert response.status_code == 404
        assert "not found" in response.json()["detail"].lower()


SECRET = "secret internal detail"


class _Exploding:
    """Every attribute, and every call, raises with ``SECRET``."""

    def __getattr__(self, name: str) -> Self:
        return self

    def __call__(self, *args: object, **kwargs: object) -> None:
        raise RuntimeError(SECRET)


class TestFailuresKeepTheirTextInTheLog:
    """A failing provider's text can carry keys, paths or SQL: it goes to
    the log, never to the client. ``/ai/synthesize`` takes form fields."""

    @pytest.mark.parametrize(
        ("method", "path", "kwargs"),
        [
            ("post", "/api/v1/ai/transcribe", {"files": {"audio": ("a.wav", b"x")}}),
            ("post", "/api/v1/ai/voice-chat", {"files": {"audio": ("a.wav", b"x")}}),
            ("post", "/api/v1/ai/synthesize", {"data": {"text": "hi"}}),
            ("post", "/api/v1/ai/synthesize/stream", {"data": {"text": "hi"}}),
            ("get", "/api/v1/ai/stt/status", {}),
            ("get", "/api/v1/ai/tts/status", {}),
        ],
    )
    def test_speech_routes(
        self, client: TestClient, method: str, path: str, kwargs: dict[str, object]
    ) -> None:
        with patch("app.components.backend.api.ai.speech.ai_service", _Exploding()):
            response = getattr(client, method)(path, **kwargs)
        assert SECRET not in response.text

    def test_voice_preview_says_why_it_could_not(self, client: TestClient) -> None:
        """What the provider's answer means reaches the page; its text does not."""

        class _Speaker:
            async def synthesize(self, request: object, **_: object) -> None:
                raise RuntimeError(SECRET) from AnsweredError(503, SECRET)

        with patch(
            "app.components.backend.api.voice.router.TTSService",
            return_value=_Speaker(),
        ):
            response = client.get(f"{VOICE}/preview/{OpenAIVoice.ALLOY.value}")
        assert response.status_code == 503
        assert "busy" in response.json()["detail"]
        assert SECRET not in response.text


def _wrapped(cause: BaseException) -> RuntimeError:
    """``cause`` as a provider raises it: under its own text."""
    failed = RuntimeError(SECRET)
    failed.__cause__ = cause
    return failed


class TestTranscribeSaysWhyItCouldNot:
    """The app's own refusal is the answer, itself or as the cause; any
    other failure is only said to have happened."""

    @pytest.mark.usefixtures("sign_in_off")
    @pytest.mark.parametrize(
        ("failure", "detail"),
        [
            (SpeechServerError("downloading its model"), "downloading its model"),
            (CannotRunError("HEARING_BASE_URL missing"), "HEARING_BASE_URL missing"),
            (_wrapped(SpeechServerError("not running")), "not running"),
            (_wrapped(CannotRunError("no address")), "no address"),
            (RuntimeError(SECRET), "Transcription failed"),
            (_wrapped(AnsweredError(503, SECRET)), "Transcription failed"),
        ],
    )
    def test_only_the_apps_own_words_are_the_answer(
        self, client: TestClient, failure: Exception, detail: str
    ) -> None:
        service = MagicMock()
        service.stt.transcribe = AsyncMock(side_effect=failure)
        with patch("app.components.backend.api.ai.speech.ai_service", service):
            response = client.post(
                "/api/v1/ai/transcribe", files={"audio": ("a.wav", b"x")}
            )

        assert response.status_code == 503
        assert response.json() == {"detail": detail}


class TestAPreviewHeardOncePlaysAtOnce:
    """A preview is said once a process for what decides its sound: a
    second play is instant (a cold local model takes ~18 s)."""

    def test_a_second_play_is_not_said_again(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.services.ai.domains.voice.tts.service import TTSService

        said: list[object] = []

        async def _said(self: object, request: object, user_id: object) -> object:
            said.append(request)
            return SpeechResult(
                audio=b"heard", format=AudioFormat.MP3, provider=TTSProvider.OPENAI
            )

        monkeypatch.setattr(TTSService, "_said", _said)
        url = f"{VOICE}/preview/{OpenAIVoice.ALLOY.value}"

        plays = [
            client.get(url),
            client.get(url),
            client.get(url, params={"speed": 1.3}),
        ]

        assert [r.content for r in plays] == [b"heard"] * 3
        assert len(said) == 2  # the slower one is another sound


class TestVoiceChatCarriesTheTurn:
    """The route passes what a typed turn passes, so the caller - not the
    stack - decides which agent answers."""

    @pytest.mark.usefixtures("sign_in_off")
    def test_agent_surface_user_conversation_and_hint(self, client: TestClient) -> None:
        turn = {
            "conversation_id": "c-1",
            "user_id": "0",
            "agent_slug": "helper",
            "surface": "support",
            "transcription_hint": "Illiana",
        }
        service = MagicMock()
        service.voice_chat = AsyncMock(
            return_value=VoiceChatResponse(
                transcription=TranscriptionResult(
                    text="hi", provider=STTProvider.OPENAI_WHISPER
                ),
                full_response="hello",
                voice_response="hello",
                conversation_id="c-1",
            )
        )
        with patch("app.components.backend.api.ai.speech.ai_service", service):
            response = client.post(
                "/api/v1/ai/voice-chat",
                params=turn,
                files={"audio": ("a.webm", b"x", "audio/webm")},
            )

        assert response.status_code == 200
        assert turn.items() <= service.voice_chat.call_args.kwargs.items()

    @pytest.mark.usefixtures("sign_in_off")
    def test_a_spent_token_budget_says_what_to_change(self, client: TestClient) -> None:
        from app.services.ai.service import TokenLimitExhaustedError

        service = MagicMock()
        service.voice_chat = AsyncMock(side_effect=TokenLimitExhaustedError(limit=4906))
        with patch("app.components.backend.api.ai.speech.ai_service", service):
            response = client.post(
                "/api/v1/ai/voice-chat",
                files={"audio": ("a.webm", b"x", "audio/webm")},
            )

        assert response.status_code == 502
        assert "Max Tokens" in response.json()["detail"]


class TestOverview:
    """What the stack's voice uses and every model and voice there is, as
    both Overseers show it (``voice_overview``)."""

    def test_every_voice_and_model_is_a_row(self, client: TestClient) -> None:
        rows = client.get(f"{VOICE}/overview").json()["rows"]
        by_kind = {
            kind: {r["name"] for r in rows if r["kind"] == kind}
            for kind in ("voice", "tts", "use")
        }

        assert {"Marin", "Kore"} <= by_kind["voice"]
        assert "gemini-3.8-flash-tts" in by_kind["tts"]
        kore = next(r for r in rows if r["name"] == "Kore")
        assert kore["plays_on"] == "gemini-3.8-flash-tts"


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/use", {"tts_voice": "Kore"}),
        ("POST", "/design", {"voice": "alloy", "delivery": {}, "speed": 1.0}),
        ("POST", "/pronunciation", {"term": "Aegis", "say": "EE-jis"}),
        ("DELETE", "/pronunciation/Aegis", None),
    ],
)
def test_changing_how_it_speaks_is_an_admins(
    client: TestClient, method: str, path: str, body: dict[str, Any] | None
) -> None:
    if path != "/use":
        pytest.importorskip("app.services.ai.domains.voice.design")
    response = client.request(method, f"{VOICE}{path}", json=body)

    assert response.status_code in (401, 403)


class TestDesign:
    """The voice designer over the API, as the Flet Overseer reads it."""

    def test_a_design_is_heard_unsaved(
        self, client: TestClient, speaker: MagicMock
    ) -> None:
        pytest.importorskip("app.services.ai.domains.voice.design")
        from tests._voice_catalog import told

        response = client.get(
            f"{VOICE}/design/preview", params={"voice": "Kore", "style": "newsreader"}
        )

        assert response.status_code == 200
        assert response.headers["content-type"] == "audio/mpeg"
        [heard] = speaker.call_args.args
        assert heard.TTS_VOICE == "Kore"
        assert told(heard).startswith("Voice Affect: Authoritative")

    def test_a_design_that_is_not_one_is_refused(self, client: TestClient) -> None:
        pytest.importorskip("app.services.ai.domains.voice.design")
        response = client.get(f"{VOICE}/design/preview", params={"voice": "nobody"})

        assert response.status_code == 422


def test_every_profile_is_listed_at_a_glance(client: TestClient) -> None:
    pytest.importorskip("app.services.ai.domains.voice.design")
    response = client.get(f"{VOICE}/design/profiles")

    assert response.status_code == 200
    assert {
        "id",
        "name",
        "voice",
        "kind",
        "model",
        "engine",
        "local",
        "delivery",
        "speed",
        "cost",
        "state",
        "active",
        "usable",
    } <= set(response.json()[0])


@pytest.mark.queryspy(allow_n_plus_one=True)  # three requests in turn
def test_a_profile_is_duplicated_under_its_own_name(client: TestClient) -> None:
    pytest.importorskip("app.services.ai.domains.voice.design")
    as_admin(client)
    [first, *_] = client.get(f"{VOICE}/design/profiles").json()

    response = client.post(f"{VOICE}/design/profiles/{first['id']}/duplicate")
    missing = client.post(f"{VOICE}/design/profiles/999999/duplicate")

    assert response.status_code == 201
    assert response.json()["name"] == f"{first['name']} copy"
    assert missing.status_code == 404


@pytest.mark.queryspy(allow_n_plus_one=True)  # two previews, one after the other
def test_a_saved_profile_is_heard_in_its_own_voice(
    client: TestClient, speaker: MagicMock
) -> None:
    """Both Overseers' profile lists play a profile over the API."""
    pytest.importorskip("app.services.ai.domains.voice.design")
    [profile, *_] = client.get(f"{VOICE}/design/profiles").json()

    response = client.get(f"{VOICE}/design/profiles/{profile['id']}/preview")
    missing = client.get(f"{VOICE}/design/profiles/999999/preview")

    assert response.status_code == 200
    speaker.assert_called_once()
    assert speaker.call_args.args[0].TTS_VOICE == profile["voice"].lower()
    assert missing.status_code == 404


def test_what_answers_with_speech_says_so_in_the_api_docs(app: FastAPI) -> None:
    """Not JSON: a client made from the docs would try to read it as that."""
    said = {
        path: set(answers["200"]["content"])
        for path, methods in app.openapi()["paths"].items()
        if path.startswith(VOICE) and ("/preview" in path or path.endswith("/audio"))
        for answers in [how["responses"] for how in methods.values()]
    }

    assert f"{VOICE}/preview" in said
    assert all(media == {"audio/mpeg", "audio/wav"} for media in said.values()), said


def test_the_models_table_leaves_out_the_library(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Thousands of library voices would bury the table: they are reached
    through the editor's accents instead."""
    from app.services.ai.domains.voice import library
    from app.services.ai.domains.voice.models import VoiceInfo

    amelia = VoiceInfo(
        id="voice_en_gb_amelia",
        name="Amelia",
        provider_id="gemini",
        model_ids=["gemini-3.8-flash-tts"],
        description="Bright",
        gender="female",
    )
    monkeypatch.setattr(library, "KEPT", {amelia.id: amelia})
    monkeypatch.setattr(library, "TRIED", {"gemini"})

    rows = client.get(f"{VOICE}/overview").json()["rows"]

    assert "Amelia" not in {r["name"] for r in rows}
    assert "Kore" in {r["name"] for r in rows}


class TestPronunciation:
    """How every voice says terms, over the API: listed on every stack,
    changed by an admin where the stack keeps a database."""

    def test_the_list_is_read_on_every_stack(self, client: TestClient) -> None:
        listed = client.get(f"{VOICE}/pronunciation").json()

        assert {"term": "Traefik", "say": "traffic"} in listed
