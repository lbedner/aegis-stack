"""The route tests earn their keep: a thing whose routes work passes all of
them, and one broken in any of the ways routes break fails the test named
for it."""

from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.testclient import TestClient
import pytest

from tests._crud import Acts, Body, Creates, Deletes, Lists, Reads, Thing, Updates

Rows = list[Body]


def an_app(broken: str = "") -> FastAPI:
    """Notes, each its owner's, over HTTP; ``broken`` in one way."""
    app = FastAPI()
    kept: Rows = []

    def owner(authorization: str | None) -> str:
        if broken == "asks no one":
            return "me"
        if authorization is None and broken != "lets anyone in":
            raise HTTPException(401)
        return authorization or "me"

    def its(note_id: int, whose: str) -> Body:
        """The note, to its owner alone."""
        for note in kept:
            if note["id"] == note_id and (
                note["owner"] == whose or broken == "is everyone's"
            ):
                return note
        raise HTTPException(404)

    def told(note: Body) -> Body:
        hidden = () if broken == "tells a secret" else ("secret",)
        return {name: value for name, value in note.items() if name not in hidden}

    def check(sent: Body) -> None:
        if sent.get("title") == " " and broken != "takes a blank":
            raise HTTPException(400)
        if sent.get("text") == "" and broken != "takes no text":
            raise HTTPException(400)

    @app.post("/notes", status_code=200 if broken == "answers 200" else 201)
    async def make(request: Request, authorization: str | None = Header(None)) -> Any:
        whose, sent = owner(authorization), await request.json()
        check(sent)
        if "title" not in sent and broken != "needs nothing":
            raise HTTPException(422)
        if "text" not in sent and broken == "needs what may be left out":
            raise HTTPException(422)
        if any(n["title"] == sent.get("title") for n in kept):
            raise HTTPException(400, "There is one")
        text = "Pinned" if broken == "comes pinned" else ""
        note = {"id": len(kept) + 1, "title": "", "text": text, "owner": whose} | sent
        if broken != "saves nothing":
            kept.append(note | ({"text": ""} if broken == "drops a field" else {}))
        return told(note)

    @app.get("/notes")
    async def read_all(
        text: str | None = None,
        page: int = 1,
        page_size: int = 50,
        authorization: str | None = Header(None),
    ) -> Body:
        whose = authorization if broken == "lists to anyone" else owner(authorization)
        everyones = broken in ("is everyone's", "lists to anyone")
        rows = [n for n in kept if everyones or n["owner"] == whose]
        if text is not None and broken != "filters nothing":
            rows = [n for n in rows if n["text"] == text]
        start = 0 if broken == "has one page" else (page - 1) * page_size
        page_of = [told(n) for n in rows[start : start + page_size]]
        return {"notes": page_of, "total": len(rows)}

    @app.get("/notes/{note_id}")
    async def read(note_id: int, authorization: str | None = Header(None)) -> Any:
        return told(its(note_id, owner(authorization)))

    @app.patch("/notes/{note_id}")
    async def change(
        note_id: int, request: Request, authorization: str | None = Header(None)
    ) -> Any:
        whose, sent = owner(authorization), await request.json()
        if broken == "does it, then refuses":
            kept[0].update(sent)
        note = its(note_id, whose)
        if broken == "keeps a bad change":
            note.update(sent)
        check(sent)
        if broken == "changes nothing":
            return told(note | sent)
        note.update(sent | ({"text": ""} if broken == "blanks the rest" else {}))
        return told(note)

    @app.delete("/notes/{note_id}", status_code=204)
    async def delete(note_id: int, authorization: str | None = Header(None)) -> None:
        note = its(note_id, owner(authorization))
        if broken != "deletes nothing":
            kept.remove(note)

    @app.post("/notes/{note_id}/comments", status_code=201)
    async def say(
        note_id: int, request: Request, authorization: str | None = Header(None)
    ) -> Any:
        note, sent = its(note_id, owner(authorization)), await request.json()
        if "said" not in sent:
            raise HTTPException(422)
        said = note.setdefault("comments", [])
        said.append(sent | {"id": len(said) + 1})
        return said[-1]

    @app.post("/notes/{note_id}/{action}", status_code=202)
    async def act(
        note_id: int, action: str, authorization: str | None = Header(None)
    ) -> Any:
        whose, text = owner(authorization), "Pinned" if action == "pin" else ""
        if broken == "does it, then refuses":
            kept[note_id - 1 if note_id <= len(kept) else 0]["text"] = text
        note = its(note_id, whose)
        if broken != "changes nothing":
            note["text"] = text
        return told(note)

    @app.get("/notes/{note_id}/comments")
    async def heard(note_id: int, authorization: str | None = Header(None)) -> Rows:
        return its(note_id, owner(authorization)).get("comments", [])

    return app


class Notes(Creates, Lists, Reads, Updates, Deletes):
    path = "/notes"
    needs = {"title": "Milk"}
    takes = {"text": "Two pints", "secret": "Not oat"}
    refuses = ({"title": " "}, {"text": ""})
    hides = ("secret",)
    filters = ("text",)
    another = {"title": "Eggs"}
    changes = {"title": "Oat milk"}


class Pinned(Acts):
    path = "/notes"
    needs = {"title": "Milk"}
    action = "pin"
    leaves = {"text": "Pinned"}


class Unpinned(Pinned):
    """Undone, so done first."""

    action = "unpin"
    leaves = {"text": ""}

    def ready(self, caller: TestClient, at: str) -> None:
        caller.post(f"{at}/pin")


class Comments(Creates):
    """Made in a note of the caller's."""

    path = "/notes/{note_id}/comments"
    needs = {"said": "Buy oat"}

    def within(self, caller: TestClient) -> dict[str, Any]:
        note = caller.post("/notes", json={"title": "Milk"})
        return {"note_id": note.json()["id"]}


def each_test(facts: type[Thing]) -> list[Any]:
    return [
        pytest.param(facts, name, id=f"{facts.__name__}-{name}")
        for name in dir(facts)
        if name.startswith("test_")
    ]


def run(facts: type[Thing], test: str, broken: str = "") -> None:
    caller = TestClient(an_app(broken), headers={"Authorization": "me"})
    getattr(facts(), test)(caller)


@pytest.mark.parametrize(
    ("facts", "test"),
    each_test(Notes) + each_test(Comments) + each_test(Pinned) + each_test(Unpinned),
)
def test_routes_that_work_pass(facts: type[Thing], test: str) -> None:
    run(facts, test)


CREATED = "test_what_is_created_reads_back_as_sent"
TAKES = "test_it_takes_what_it_needs_and_no_less"
MAKES = "test_signed_out_nobody_makes_one"
SHOWN = "test_only_who_it_is_for_is_shown_it"
FILTERS = "test_a_filter_shows_only_what_has_it"
PAGES = "test_a_page_at_a_time_shows_each_once"
READS = "test_one_reads_back_as_sent"
READER = "test_only_who_it_is_for_reads_it"
CHANGES = "test_an_update_changes_what_it_says_and_no_more"
REFUSES = "test_a_bad_update_is_refused_and_changes_nothing"
CHANGER = "test_only_who_it_is_for_changes_it"
GONE = "test_deleted_it_is_gone"
DELETER = "test_only_who_it_is_for_deletes_it"
ACTS = "test_it_does_what_it_says"
ACTOR = "test_only_who_it_is_for_has_it_done"


@pytest.mark.parametrize(
    ("broken", "facts", "test"),
    [
        ("answers 200", Notes, CREATED),
        ("saves nothing", Notes, CREATED),
        ("drops a field", Notes, CREATED),
        ("tells a secret", Notes, CREATED),
        ("needs nothing", Notes, TAKES),
        ("needs what may be left out", Notes, TAKES),
        ("takes a blank", Notes, TAKES),
        ("takes no text", Notes, TAKES),
        ("lets anyone in", Notes, MAKES),
        ("lists to anyone", Notes, SHOWN),
        ("is everyone's", Notes, SHOWN),
        ("is everyone's", Comments, SHOWN),
        ("filters nothing", Notes, FILTERS),
        ("has one page", Notes, PAGES),
        ("drops a field", Notes, READS),
        ("tells a secret", Notes, READS),
        ("lets anyone in", Notes, READER),
        ("is everyone's", Notes, READER),
        ("changes nothing", Notes, CHANGES),
        ("blanks the rest", Notes, CHANGES),
        ("takes a blank", Notes, REFUSES),
        ("keeps a bad change", Notes, REFUSES),
        ("lets anyone in", Notes, CHANGER),
        ("is everyone's", Notes, CHANGER),
        ("deletes nothing", Notes, GONE),
        ("lets anyone in", Notes, DELETER),
        ("is everyone's", Notes, DELETER),
        ("does it, then refuses", Notes, CHANGER),
        ("changes nothing", Pinned, ACTS),
        ("comes pinned", Pinned, ACTS),
        ("changes nothing", Unpinned, ACTS),
        ("does it, then refuses", Pinned, ACTOR),
        ("does it, then refuses", Unpinned, ACTOR),
        ("lets anyone in", Pinned, ACTOR),
        ("is everyone's", Pinned, ACTOR),
    ],
)
def test_routes_broken_this_way_are_caught(
    broken: str, facts: type[Thing], test: str
) -> None:
    with pytest.raises(AssertionError):
        run(facts, test, broken)


@pytest.mark.parametrize(
    ("fact", "test"),
    [
        ("anyone_makes", MAKES),
        ("anyone_reads", SHOWN),
        ("anyone_reads", READER),
        ("anyone_changes", CHANGER),
        ("anyone_changes", DELETER),
    ],
)
def test_a_route_that_starts_asking_who_is_there_is_caught(
    fact: str, test: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Notes, fact, True)

    with pytest.raises(AssertionError):
        run(Notes, test)


@pytest.mark.parametrize(
    ("facts", "test"),
    [
        (Notes, SHOWN),
        (Notes, READER),
        (Notes, CHANGER),
        (Notes, DELETER),
        (Pinned, ACTOR),
    ],
)
def test_what_is_shared_is_everyones_who_signs_in(
    facts: type[Thing], test: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(facts, "shared", True)

    run(facts, test, "is everyone's")
    with pytest.raises(AssertionError):
        run(facts, test)


@pytest.mark.parametrize("test", [MAKES, SHOWN, READER, CHANGER, DELETER])
def test_routes_that_ask_no_one_are_said_to(
    test: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    for fact in ("anyone_makes", "anyone_reads", "anyone_changes"):
        monkeypatch.setattr(Notes, fact, True)

    run(Notes, test, "asks no one")
