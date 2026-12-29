"""The pastebox: OS-clipboard images pasted anywhere on the dashboard.

Generic framework plumbing, deliberately not tied to any service: a
browser-side capture script (injected into the dashboard page) posts
pasted images to ``/api/v1/pastebox``; any consumer surface drains the
staged images and decides what they mean (chat attaches them to the
next message). The box is instance-wide and drain-once: whichever open
consumer drains first owns the paste.
"""

import base64
from pathlib import Path

from fastapi.testclient import TestClient
import pytest
from starlette.types import Message, Receive, Scope, Send

from app.components.backend.middleware.dashboard_scripts import (
    DashboardScriptsMiddleware,
    inject_dashboard_scripts,
)
from app.core.appearance import FLET_MODE_KEY, HTMX_MODE_KEY
from app.core.pastebox import Pastebox
from tests._audit import as_admin

_PNG = b"\x89PNG fake bytes"


class TestPasteboxStore:
    def test_stage_and_drain_once(self) -> None:
        box = Pastebox()
        box.stage(media_type="image/png", data=_PNG, name="shot.png")

        drained = box.drain()

        assert [(i["media_type"], i["name"]) for i in drained] == [
            ("image/png", "shot.png")
        ]
        assert base64.b64decode(drained[0]["data_b64"]) == _PNG
        assert box.drain() == []

    def test_the_box_keeps_only_the_newest(self) -> None:
        box = Pastebox(max_items=2)
        for n in ("a.png", "b.png", "c.png"):
            box.stage(media_type="image/png", data=_PNG, name=n)

        assert [i["name"] for i in box.drain()] == ["b.png", "c.png"]

    def test_incoming_marks_count_until_the_upload_stages(self) -> None:
        """The "receiving" indicator's source of truth: the capture
        script pings before uploading, and staging consumes the mark."""
        box = Pastebox()
        box.mark_incoming()
        box.mark_incoming()
        assert box.incoming() == 2

        box.stage(media_type="image/png", data=_PNG, name="a.png")
        assert box.incoming() == 1

    def test_stale_incoming_marks_expire(self) -> None:
        """A failed upload must not pin the indicator forever."""
        clock = [100.0]
        box = Pastebox(now=lambda: clock[0])
        box.mark_incoming()
        assert box.incoming() == 1

        clock[0] += 30.0
        assert box.incoming() == 0


class TestPasteboxEndpoints:
    @pytest.fixture
    def client(self, client: TestClient) -> TestClient:
        return as_admin(client)

    def test_paste_then_drain_roundtrip(self, client: TestClient) -> None:
        posted = client.post(
            "/api/v1/pastebox",
            files={"file": ("pasted.png", _PNG, "image/png")},
        )
        assert posted.status_code == 200
        assert posted.json()["staged"] == 1

        drained = client.post("/api/v1/pastebox/drain")
        assert drained.status_code == 200
        (item,) = drained.json()["items"]
        assert item["media_type"] == "image/png"
        assert item["name"] == "pasted.png"
        assert base64.b64decode(item["data_b64"]) == _PNG

        assert client.post("/api/v1/pastebox/drain").json()["items"] == []

    def test_incoming_ping_shows_up_in_drain_until_staged(
        self, client: TestClient
    ) -> None:
        assert client.post("/api/v1/pastebox/incoming").status_code == 200

        first = client.post("/api/v1/pastebox/drain").json()
        assert first["incoming"] == 1

        client.post(
            "/api/v1/pastebox",
            files={"file": ("pasted.png", _PNG, "image/png")},
        )
        second = client.post("/api/v1/pastebox/drain").json()
        assert second["incoming"] == 0
        assert [i["name"] for i in second["items"]] == ["pasted.png"]

    def test_non_images_are_refused(self, client: TestClient) -> None:
        response = client.post(
            "/api/v1/pastebox",
            files={"file": ("notes.pdf", b"%PDF", "application/pdf")},
        )
        assert response.status_code == 415


class TestPasteScriptInjection:
    def test_script_lands_before_closing_head(self) -> None:
        html = b"<html><head><title>x</title></head><body></body></html>"

        patched = inject_dashboard_scripts(html)

        assert b"navigator" not in html  # untouched input
        assert patched.index(b"<script>") < patched.index(b"</head>")
        assert b"/api/v1/pastebox" in patched

    def test_html_without_head_is_left_alone(self) -> None:
        blob = b'{"not": "html"}'
        assert inject_dashboard_scripts(blob) == blob


class TestModeBridgeInjection:
    """Overseer's light/dark mode is htmx's (#629): the dashboard page
    carries htmx's stored mode into Flet's client storage before Flutter
    boots, and carries Overseer's toggle back."""

    def test_bridge_names_both_keys(self) -> None:
        patched = inject_dashboard_scripts(b"<html><head></head></html>")
        head = patched.split(b"</head>")[0]
        assert f'"flutter.{FLET_MODE_KEY}"'.encode() in head
        assert f'"{HTMX_MODE_KEY}"'.encode() in head

    def test_htmx_key_is_where_htmx_keeps_its_mode(self) -> None:
        script = Path("app/components/web_frontend/static/js/theme.js")
        if not script.exists():
            pytest.skip("no htmx frontend in this stack")
        assert f"localStorage.getItem('{HTMX_MODE_KEY}')" in script.read_text()


class TestPasteCaptureUnderPathsend:
    """Servers that offer ``http.response.pathsend`` hand the file off to the
    server instead of streaming a body, so a middleware that rewrites HTML
    sees a ``pathsend`` message where it expected bytes. The dashboard index
    still has to arrive injected, and the server must never be handed a body
    before a start.
    """

    async def _serve(
        self,
        tmp_path: Path,
        *,
        extensions: dict[str, dict[str, object]],
        path: str = "/dashboard/",
        content_type: bytes = b"text/html; charset=utf-8",
    ) -> list[Message]:
        index = tmp_path / "index.html"
        index.write_bytes(b"<html><head></head><body>hi</body></html>")

        async def file_app(scope: Scope, receive: Receive, send: Send) -> None:
            # Mirrors starlette's FileResponse: pathsend when it is offered.
            await send(
                {
                    "type": "http.response.start",
                    "status": 200,
                    "headers": [
                        (b"content-type", content_type),
                        (b"content-length", str(index.stat().st_size).encode()),
                    ],
                }
            )
            if "http.response.pathsend" in scope.get("extensions", {}):
                await send({"type": "http.response.pathsend", "path": str(index)})
                return
            await send({"type": "http.response.body", "body": index.read_bytes()})

        sent: list[Message] = []
        started = False

        async def send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            elif not started:
                # The server's own guard, which is what produced the 500.
                raise RuntimeError("ASGI flow error: Response not started")
            sent.append(message)

        async def receive() -> Message:
            return {"type": "http.disconnect"}

        scope: Scope = {"type": "http", "path": path, "extensions": extensions}
        await DashboardScriptsMiddleware(file_app)(scope, receive, send)
        return sent

    async def test_dashboard_html_is_injected_when_the_server_offers_pathsend(
        self, tmp_path: Path
    ) -> None:
        sent = await self._serve(
            tmp_path, extensions={"http.response.pathsend": {}}
        )

        types = [message["type"] for message in sent]
        assert "http.response.pathsend" not in types
        assert types[0] == "http.response.start"
        body = b"".join(
            message.get("body", b"")
            for message in sent
            if message["type"] == "http.response.body"
        )
        assert b"/api/v1/pastebox" in body
        headers = dict(sent[0]["headers"])
        assert headers[b"content-length"] == str(len(body)).encode()

    async def test_non_html_keeps_the_zero_copy_pathsend(
        self, tmp_path: Path
    ) -> None:
        # Flet's bundle assets are large; buffering them to inject nothing
        # would trade the server's sendfile for pointless memory.
        sent = await self._serve(
            tmp_path,
            extensions={"http.response.pathsend": {}},
            path="/dashboard/main.dart.js",
            content_type=b"application/javascript",
        )

        assert [message["type"] for message in sent] == [
            "http.response.start",
            "http.response.pathsend",
        ]

    async def test_servers_without_pathsend_are_unaffected(
        self, tmp_path: Path
    ) -> None:
        sent = await self._serve(tmp_path, extensions={})

        body = b"".join(
            message.get("body", b"")
            for message in sent
            if message["type"] == "http.response.body"
        )
        assert b"/api/v1/pastebox" in body
