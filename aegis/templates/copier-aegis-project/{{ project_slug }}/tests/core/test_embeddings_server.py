"""The embeddings server the inference component runs
(``app/core/embeddings_server.py``): what it answers about itself. The
server is a stub; the real client's requests are answered in the test."""

import pytest

from app.core import embeddings_server
from tests._speech_server import serving

URL = "http://localhost:8081"
HELD = {"/v1/models": {"object": "list", "data": [{"id": "nomic-embed-text"}]}}


async def test_a_reading_has_the_model_it_holds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    serving(monkeypatch, HELD)

    reading = await embeddings_server.read(URL)

    assert reading.available
    assert reading.models == ["nomic-embed-text"]


async def test_a_server_that_does_not_answer_says_why(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    serving(monkeypatch, {})

    reading = await embeddings_server.read(URL)

    assert not reading.available
    assert "404" in (reading.error or "")
