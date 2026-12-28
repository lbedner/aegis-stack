"""The network, stood in for where a module calls ``urlopen``."""

import io
import json
from typing import Any
from urllib.request import Request

import pytest


def answer_urlopen(
    monkeypatch: pytest.MonkeyPatch, target: str, answer: Any
) -> list[str]:
    """``target`` answers with ``answer`` as JSON, or raises it when it is an
    error; the urls it is asked."""
    asked: list[str] = []

    def urlopen(request: Request, timeout: float) -> io.BytesIO:
        asked.append(request.full_url)
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(json.dumps(answer).encode())

    monkeypatch.setattr(target, urlopen)
    return asked
