"""A live call's own markup, in the pages that offer one: the phone and
its call bar beside the composer, and the stage, the call full screen. The
call itself is ``test_chat_live``'s."""

from fastapi.testclient import TestClient
import pytest

from app.components.web_frontend import chat_surface
from app.components.web_frontend.overseer_ai_chat import OVERSEER
from tests.web import cards
from tests.web.conftest import HX
from tests.web.dom import none, one, text

PAGE = "/overseer/services/ai/chat"
SOCKET = f"{OVERSEER.path}/live/ws"
STAGE = f"{OVERSEER.path}/stage"

client = cards.client


class TestTheControls:
    @pytest.mark.parametrize("headers", [{}, HX], ids=["page", "hx"])
    def test_the_call_bar_says_how_the_call_goes(
        self, client: TestClient, headers: dict[str, str]
    ) -> None:
        """Her opening can be a long read, so it is Calling... until her
        first word (voice.js sets ``ringing``), not Live. A picture is the
        composer's own picker's: one input, one set of checks (chat.js),
        whichever row is showing. The cost splits on hover: the wording is
        the page's, voice.js fills in the figures."""
        page = client.get(PAGE, headers=headers).text
        assert text(one(page, "#chat-call [data-call-ringing]")) == "Calling..."
        assert text(one(page, "#chat-call [data-call-live]")) == "Live"
        one(page, "#chat-composer input#chat-attach")
        one(page, "#chat-call label[for=chat-attach]")
        split = one(page, "#chat-call template#chat-call-split")
        for figure in ("voice", "thinking"):
            one(split, f"[data-call-{figure}]")

    def test_the_phone_and_its_hidden_call_bar_wait_in_the_page(
        self, client: TestClient
    ) -> None:
        page = client.get(PAGE).text
        button = one(page, "#chat-composer button#chat-live")
        assert button.get("data-relay") == SOCKET
        assert "mic-worklet" in (button.get("data-worklet") or "")
        assert button.get("data-state") == "idle"

        # A step running is its own state, not the connecting spinner.
        drawn = {
            e.get("data-mic-visual") for e in button.cssselect("[data-mic-visual]")
        }
        assert drawn == {"recording", "thinking", "speaking", "working"}

        assert one(page, "#chat-call").get("hidden") is not None
        assert one(page, "#chat-call button#chat-mute").get("aria-pressed") == "false"
        one(page, "#chat-call button#chat-hang-up")
        for figure in ("timer", "cost", "engine"):
            one(page, f"#chat-call [data-call-{figure}]")
        # ``dropped``: the socket closed with no word from the server (the
        # webserver process killed), said rather than hung up in silence.
        for state in ("ringing", "live", "working", "muted", "dropped"):
            one(page, f"template#chat-mic-states [data-state={state}]")
        # The quiet, counted down to the hang-up on the status line.
        one(page, "template#chat-mic-states [data-state=hanging-up] [data-countdown]")

        one(page, "template#chat-live-card")

        # The step she is on is the status line's; her saved reply folds them all. A
        # turn of open steps in the thread as well read each one twice (2026-11-29).
        none(page, "template#chat-live-turn")

        one(page, f'#chat a[href="{STAGE}"]')


class TestTheStage:
    """A call, full screen: her figure in the middle is the phone, on the
    chat's own socket; what she draws lands in front of it."""

    def test_the_stage_is_the_phone_with_cards_in_front_of_it(
        self, client: TestClient
    ) -> None:
        page = client.get(STAGE).text
        figure = one(page, "button#chat-live")
        assert figure.get("data-relay") == SOCKET
        assert "mic-worklet" in (figure.get("data-worklet") or "")
        assert "idle" in (figure.get("data-voice") or "")  # the quiet she counts
        assert figure.cssselect("img")
        drawn = {
            e.get("data-mic-visual") for e in figure.cssselect("[data-mic-visual]")
        }
        assert drawn == {"recording", "thinking", "speaking", "working"}

        one(page, "#chat-stage #chat-stage-front")
        one(page, "#chat-stage #chat-stage-strip")
        one(page, "template#chat-live-card")
        assert 'id="chat-thread"' not in page

        # The card in front is the one the dialog opens, not the thread's small one
        # (2026-11-16: a pie the size of a thumbnail with the screen empty around it);
        # voice.js asks for that size.
        front = one(page, "#chat-stage-front")
        assert front.get("data-card-size") == "large"

        # A new card swapped places with the one up, which dropped into the strip
        # (2026-11-16: awkward). The cards are the app's own tabs (``tabbed``, app.js
        # ``showTab``): each a panel in the front and a tab in the strip below, the
        # one up underlined; stage.js adds them.
        stage = one(page, "#chat-stage")
        assert stage.get("data-tabs")
        assert one(page, "#chat-stage #chat-stage-strip").get("role") == "tablist"
        tab = one(page, "template#chat-stage-tab button")
        assert tab.get("role") == "tab"
        assert "tab" in tab.get("class", "").split()
        assert one(page, 'script[src*="js/stage"]') is not None  # hashed name

        # Once a card is up she steps aside as a speaker tile: her name and the line
        # she is saying, the card the subject (voice.js).
        one(page, "#chat-stage #chat-stage-line")

        one(page, "#chat-call button#chat-mute")
        one(page, "#chat-call button#chat-hang-up")
        one(page, "#chat-mic-status")
        one(page, "template#chat-mic-states [data-state=live]")
        # No composer on the stage, so no picture to pick from it.
        assert not one(page, "#chat-call").cssselect("label[for=chat-attach]")

    def test_overseer_builds_a_stack_on_the_stage(self, client: TestClient) -> None:
        link = one(client.get(f"{OVERSEER.path}/drawer").text, "a[data-build-stack]")
        assert link.get("href") == f"{STAGE}?opening=build"

    @pytest.mark.queryspy(threshold=3)  # two pages in turn: 2 by design
    def test_opened_to_build_a_stack_it_says_so(self, client: TestClient) -> None:
        """Overseer's way to build a stack (BM-05): the stage the call opens
        on it from; an opening the server has no line for is dropped."""
        page = client.get(STAGE, params={"opening": "build"}).text
        assert one(page, "#chat-stage").get("data-opening") == "build"
        page = client.get(STAGE, params={"opening": "anything"}).text
        assert one(page, "#chat-stage").get("data-opening") is None

    def test_it_carries_on_the_conversation_the_chat_had_open(
        self, client: TestClient
    ) -> None:
        page = client.get(STAGE, params={"conversation_id": "c1"}).text
        assert one(page, "#chat-stage input#chat-conversation").get("value") == "c1"

    def test_a_mount_without_calls_has_no_stage(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(chat_surface, "HAS_CALLS", False)
        assert client.get(STAGE).status_code == 404
        assert f'href="{STAGE}"' not in client.get(PAGE).text
