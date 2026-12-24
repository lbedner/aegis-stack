"""``Creates`` earns its keep: a route that works passes all of it, and one
broken in any of the ways routes break fails the test named for it."""

from collections.abc import Callable
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.testclient import TestClient
import pytest

from tests._creates import Creates

Rows = list[dict[str, Any]]


def an_app(broken: str = "") -> FastAPI:
    """Notes, each its owner's, over HTTP; ``broken`` in one way."""
    app, kept = FastAPI(), []

    def owner(authorization: str | None) -> str:
        if authorization is None and broken != "lets anyone in":
            raise HTTPException(401)
        return authorization or ""

    @app.post("/notes", status_code=200 if broken == "answers 200" else 201)
    async def make(request: Request, authorization: str | None = Header(None)) -> Any:
        whose, sent = owner(authorization), await request.json()
        if "title" not in sent and broken != "needs nothing":
            raise HTTPException(422)
        if sent.get("title") == " " and broken != "takes a blank":
            raise HTTPException(400)
        if "text" not in sent and broken == "needs what may be left out":
            raise HTTPException(422)
        note = {"id": len(kept) + 1, "title": "", "text": ""} | sent
        saved = note | ({"text": ""} if broken == "drops a field" else {})
        if broken != "saves nothing":
            kept.append(saved | {"owner": whose})
        return note

    @app.get("/notes")
    async def read(authorization: str | None = Header(None)) -> Rows:
        whose = authorization if broken == "lists to anyone" else owner(authorization)
        everyones = broken in ("lists everyone's", "lists to anyone")
        return [n for n in kept if everyones or n["owner"] == whose]

    return app


class Notes(Creates):
    path = "/notes"
    needs = {"title": "Milk"}
    takes = {"text": "Two pints"}
    refuses = ({"title": " "},)


def signed_in(app: FastAPI) -> TestClient:
    return TestClient(app, headers={"Authorization": "me"})


READS_BACK = Notes.test_what_is_created_reads_back_as_sent
NEEDS = Notes.test_it_takes_what_it_needs_and_no_less
SIGNED_OUT = Notes.test_signed_out_nobody_makes_or_lists_one
OWN = Notes.test_nobody_else_is_shown_it
ALL = (READS_BACK, NEEDS, SIGNED_OUT, OWN)


@pytest.mark.parametrize("check", ALL)
def test_a_route_that_works_passes(check: Callable[..., None]) -> None:
    check(Notes(), signed_in(an_app()))


@pytest.mark.parametrize(
    ("broken", "check"),
    [
        ("answers 200", READS_BACK),
        ("saves nothing", READS_BACK),
        ("drops a field", READS_BACK),
        ("needs what may be left out", NEEDS),
        ("needs nothing", NEEDS),
        ("takes a blank", NEEDS),
        ("lets anyone in", SIGNED_OUT),
        ("lists to anyone", SIGNED_OUT),
        ("lists everyone's", OWN),
    ],
)
def test_a_route_broken_this_way_is_caught(
    broken: str, check: Callable[..., None]
) -> None:
    with pytest.raises(AssertionError):
        check(Notes(), signed_in(an_app(broken)))


@pytest.mark.parametrize("fact", ["anyone_makes", "anyone_reads"])
def test_a_route_that_starts_asking_who_is_there_is_caught(
    fact: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Notes, fact, True)

    with pytest.raises(AssertionError):
        SIGNED_OUT(Notes(), signed_in(an_app()))
