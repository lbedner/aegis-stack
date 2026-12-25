"""The tests of a thing's routes (made, read, listed, changed, deleted), from
what is known of it.

A test class says which it has, ``class TestNotes(Creates, Updates, Deletes)``,
and states the facts once; the bases hold the tests, the same for every thing
(``Notes`` in ``tests/test_crud.py`` is one). What only this one does is a
test of its own in the same class. Where one of these is not true of it,
override it there and say why.
"""

from collections.abc import Callable
from importlib.util import find_spec
from typing import Any, ClassVar

from fastapi.testclient import TestClient
from httpx import Response
import pytest

from tests._session import in_turn

Body = dict[str, Any]

REFUSED = (400, 422)
DONE = range(200, 300)

# A mark, so the app is not started for a test that then skips.
with_sign_in = pytest.mark.skipif(
    find_spec("app.models.user") is None, reason="no one signs in here"
)


class Thing:
    """State the facts by hand: read from the route's own schema, they would
    change with it and catch nothing."""

    # Where one is made, as the app serves it: ``/orgs/{org_id}/members``.
    path: ClassVar[str]
    # The least it takes: without any one of these it refuses.
    needs: ClassVar[Body]
    # What may be left out, each at a value that is not its default.
    takes: ClassVar[Body] = {}
    # Values it refuses, each put over ``needs``.
    refuses: ClassVar[tuple[Body, ...]] = ()
    # What it keeps and does not tell back: a password.
    hides: ClassVar[tuple[str, ...]] = ()
    # Where what was made shows, if not at ``path``.
    listed_at: ClassVar[str] = ""
    id_key: ClassVar[str] = "id"
    # Whether signing in is not asked for: to make one, to read them, or to
    # change or delete one.
    anyone_makes: ClassVar[bool] = False
    anyone_reads: ClassVar[bool] = False
    anyone_changes: ClassVar[bool] = False
    # Whether it is everyone's who signs in, not its maker's.
    shared: ClassVar[bool] = False
    # What someone it is not for is told: by default, that there is none.
    kept_from: ClassVar[int] = 404

    @pytest.fixture
    def caller(self, authenticated_client: TestClient) -> TestClient:
        """Whose it is. Override it where making one takes more."""
        return authenticated_client

    def within(self, caller: TestClient) -> dict[str, Any]:
        """The ids ``path`` asks for. Override it to make, as ``caller``, what
        the new one belongs to."""
        return {}

    def send(self, caller: TestClient, at: str, body: Body) -> Response:
        """Ask for one. Override it where that is not a JSON body: a form, a
        file."""
        return caller.post(at, json=body)

    def made(self, told: Any) -> Body:
        """The one made, in what its route answers. Override it where that is
        more than the one."""
        return told

    def one(self, at: str, made: Body) -> str:
        """Where the one made is by itself, ``at`` where it was made."""
        return f"{at}/{made[self.id_key]}"

    def _places(self, caller: TestClient) -> tuple[str, str]:
        """Where one is made and where it shows, with the ids they ask for."""
        ids = self.within(caller)
        return self.path.format(**ids), (self.listed_at or self.path).format(**ids)

    @property
    def _all(self) -> Body:
        """All it takes."""
        return self.needs | self.takes

    def _made(self, caller: TestClient, at: str, body: Body) -> Body:
        answer = self.send(caller, at, body)
        assert answer.status_code == 201, answer.text
        return self.made(answer.json())

    def _whole(self, caller: TestClient) -> tuple[str, str, Body]:
        """One made with all it takes: where it is, where it shows, and it."""
        at, listed_at = self._places(caller)
        made = self._made(caller, at, self._all)
        return self.one(at, made), listed_at, made

    def _shown(self, answer: Response) -> dict[Any, Body]:
        """What a list shows, by id: the answer, or the one list in it."""
        assert answer.status_code == 200, answer.text
        told = answer.json()
        if isinstance(told, dict):
            [told] = [value for value in told.values() if isinstance(value, list)]
        rows: list[Body] = told
        return {row[self.id_key]: row for row in rows}

    def _kept(self, caller: TestClient, listed_at: str, made: Body) -> Body | None:
        """The one made, as the list shows it now; None where it does not."""
        return self._shown(caller.get(listed_at)).get(made[self.id_key])

    def _tells(self, told: Body | None, sent: Body) -> None:
        """``told`` is what was ``sent``, and gives nothing away."""
        assert told is not None, "made, and not shown"
        assert not told.keys() & set(self.hides)
        shown = {k: v for k, v in sent.items() if k not in self.hides}
        assert {name: told.get(name) for name in shown} == shown

    def _others(self, caller: TestClient, ask: Callable[[], Response]) -> list[int]:
        """How ``ask`` answers with nobody signed in, then someone else."""
        # Again, for ``tests/test_crud.py``: calling a test skips no mark.
        pytest.importorskip("app.models.user")
        from tests._bearer import bearer

        mine = caller.headers.pop("Authorization")
        nobody = ask().status_code
        # Someone the suite seeds (``KNOWN_OWNER_IDS``).
        caller.headers.update(bearer("owner999@example.com"))
        someone = ask().status_code
        caller.headers["Authorization"] = mine
        return [nobody, someone]

    def _only_its(
        self, caller: TestClient, change: Callable[[str], Response], now: Body
    ) -> None:
        """Only who one is for may ``change`` it, which leaves it ``now``."""
        at, listed_at, made = self._whole(caller)
        before = self._kept(caller, listed_at, made)

        nobody, someone = self._others(caller, lambda: change(at))

        changed = self.shared or self.anyone_changes
        assert nobody in (DONE if self.anyone_changes else (401,))
        assert someone in (DONE if changed else (self.kept_from,))
        kept = self._kept(caller, listed_at, made)
        if changed:
            self._tells(kept, self._all | now)
        else:
            assert kept == before, "refused, and done all the same"

    def _none(self, at: str) -> str:
        """Where there is none, beside the one ``at``."""
        return f"{at.rpartition('/')[0]}/999999"


class AnOperators(Thing):
    """Whoever runs the app makes one: say it before ``Creates``."""

    kept_from = 403

    @pytest.fixture
    def caller(self, operator: TestClient) -> TestClient:
        return operator


class Creates(Thing):
    """A POST that makes one."""

    @in_turn
    def test_what_is_created_reads_back_as_sent(self, caller: TestClient) -> None:
        _, listed_at, made = self._whole(caller)

        kept = self._kept(caller, listed_at, made)

        for told in (made, kept):
            self._tells(told, self._all)

    @in_turn
    def test_it_takes_what_it_needs_and_no_less(self, caller: TestClient) -> None:
        at, _ = self._places(caller)
        less = [
            {k: v for k, v in self.needs.items() if k != name} for name in self.needs
        ]
        bad = less + [self.needs | wrong for wrong in self.refuses]

        # Before a good one: after it, a bad one could be refused as its twin.
        answers = [(body, self.send(caller, at, body)) for body in bad]

        assert [body for body, a in answers if a.status_code not in REFUSED] == []
        self._made(caller, at, self.needs)

    @with_sign_in
    @in_turn
    def test_only_who_it_is_for_is_shown_it(self, caller: TestClient) -> None:
        at, listed_at = self._places(caller)
        made, seen = self._made(caller, at, self.needs), []

        def ask() -> Response:
            answer = caller.get(listed_at)
            told = self._shown(answer) if answer.status_code == 200 else {}
            seen.append(made[self.id_key] in told)
            return answer

        nobody, _ = self._others(caller, ask)

        assert nobody == (200 if self.anyone_reads else 401)
        assert seen == [self.anyone_reads, self.shared or self.anyone_reads]

    @with_sign_in
    @in_turn
    def test_signed_out_nobody_makes_one(self, caller: TestClient) -> None:
        at, _ = self._places(caller)
        del caller.headers["Authorization"]

        made = self.send(caller, at, self.needs)

        assert made.status_code == (201 if self.anyone_makes else 401)


class Lists(Thing):
    """A GET of them all, by ``page`` and ``page_size``."""

    # Fields of ``takes`` the list is narrowed by, each its query's own name.
    filters: ClassVar[tuple[str, ...]] = ()
    # What a second one differs by, where there cannot be two alike.
    another: ClassVar[Body] = {}

    def _two(self, caller: TestClient) -> tuple[str, Any, Any]:
        """Where they show, one with the least it takes and one with it all."""
        at, listed_at = self._places(caller)
        plain = self._made(caller, at, self.needs | self.another)
        full = self._made(caller, at, self._all)
        return listed_at, plain[self.id_key], full[self.id_key]

    @in_turn
    def test_a_filter_shows_only_what_has_it(self, caller: TestClient) -> None:
        listed_at, plain, full = self._two(caller)
        asked: list[Body] = [{}, *({name: self.takes[name]} for name in self.filters)]

        shown = [set(self._shown(caller.get(listed_at, params=q))) for q in asked]

        assert shown == [{plain, full}] + [{full}] * len(self.filters)

    @in_turn
    def test_a_page_at_a_time_shows_each_once(self, caller: TestClient) -> None:
        listed_at, *both = self._two(caller)

        pages = [
            list(
                self._shown(
                    caller.get(listed_at, params={"page": page, "page_size": 1})
                )
            )
            for page in (1, 2, 3)
        ]

        assert [len(page) for page in pages] == [1, 1, 0]
        assert {*pages[0], *pages[1]} == set(both)


class Reads(Thing):
    """A GET of one."""

    @in_turn
    def test_one_reads_back_as_sent(self, caller: TestClient) -> None:
        at, _, _ = self._whole(caller)

        self._tells(caller.get(at).json(), self._all)
        assert caller.get(self._none(at)).status_code == 404

    @with_sign_in
    @in_turn
    def test_only_who_it_is_for_reads_it(self, caller: TestClient) -> None:
        at, _, _ = self._whole(caller)

        nobody, someone = self._others(caller, lambda: caller.get(at))

        assert nobody == (200 if self.anyone_reads else 401)
        assert someone == (200 if self.shared or self.anyone_reads else self.kept_from)


class Updates(Thing):
    """A PATCH of one, or a PUT, which is sent the whole of it."""

    # What changes, each to a value it was not made with.
    changes: ClassVar[Body]
    changed_by: ClassVar[str] = "PATCH"
    # Where the change is said: the body, or the query ("params").
    changed_in: ClassVar[str] = "json"

    def change(self, caller: TestClient, at: str, body: Body) -> Response:
        """Ask for a change."""
        return caller.request(self.changed_by, at, **{self.changed_in: body})

    def _said(self, changes: Body) -> Body:
        """What says ``changes``: the whole of it, to a PUT."""
        whole = self._all if self.changed_by == "PUT" else {}
        return whole | changes

    @in_turn
    def test_an_update_changes_what_it_says_and_no_more(
        self, caller: TestClient
    ) -> None:
        at, listed_at, made = self._whole(caller)

        answer = self.change(caller, at, self._said(self.changes))

        assert answer.status_code == 200, answer.text
        kept = self._kept(caller, listed_at, made)
        for told in (self.made(answer.json()), kept):
            self._tells(told, self._all | self.changes)

    @in_turn
    def test_a_bad_update_is_refused_and_changes_nothing(
        self, caller: TestClient
    ) -> None:
        at, listed_at, made = self._whole(caller)
        bad = [wrong for wrong in self.refuses if wrong.keys() <= self.changes.keys()]

        answers = [(b, self.change(caller, at, self._said(b))) for b in bad]
        none = self.change(caller, self._none(at), self._said(self.changes))

        assert [b for b, a in answers if a.status_code not in REFUSED] == []
        assert none.status_code in (404, self.kept_from)
        kept = self._kept(caller, listed_at, made)
        self._tells(kept, self._all)

    @with_sign_in
    @in_turn
    def test_only_who_it_is_for_changes_it(self, caller: TestClient) -> None:
        said = self._said(self.changes)
        self._only_its(caller, lambda at: self.change(caller, at, said), self.changes)


class Acts(Thing):
    """A POST that does something to one: publishes it, restores it. A class
    for each, its facts the thing's own."""

    # What is asked, after the one's own path, and what is sent with it.
    action: ClassVar[str]
    sends: ClassVar[Body] = {}
    # What it shows once done, each a value it was not made with.
    leaves: ClassVar[Body]

    def ready(self, caller: TestClient, at: str) -> None:
        """Make the one ``at`` what it can be done to: to restore one, delete
        it first."""

    def _whole(self, caller: TestClient) -> tuple[str, str, Body]:
        at, listed_at, made = super()._whole(caller)
        self.ready(caller, at)
        return at, listed_at, made

    def act(self, caller: TestClient, at: str) -> Response:
        return caller.post(f"{at}/{self.action}", json=self.sends)

    @in_turn
    def test_it_does_what_it_says(self, caller: TestClient) -> None:
        at, listed_at, made = self._whole(caller)
        before = self._kept(caller, listed_at, made) or {}

        answer = self.act(caller, at)
        none = self.act(caller, self._none(at))

        assert not self.leaves.items() <= before.items(), "it was so already"
        assert answer.is_success, answer.text
        assert none.status_code in (404, self.kept_from)
        kept = self._kept(caller, listed_at, made)
        self._tells(kept, self._all | self.leaves)

    @with_sign_in
    @in_turn
    def test_only_who_it_is_for_has_it_done(self, caller: TestClient) -> None:
        self._only_its(caller, lambda at: self.act(caller, at), self.leaves)


class Deletes(Thing):
    """A DELETE of one."""

    @in_turn
    def test_deleted_it_is_gone(self, caller: TestClient) -> None:
        at, listed_at, made = self._whole(caller)

        answer, again = caller.delete(at), caller.delete(at)

        assert answer.status_code in (200, 204), answer.text
        assert self._kept(caller, listed_at, made) is None
        assert again.status_code == 404

    @with_sign_in
    @in_turn
    def test_only_who_it_is_for_deletes_it(self, caller: TestClient) -> None:
        at, listed_at, made = self._whole(caller)

        nobody, someone = self._others(caller, lambda: caller.delete(at))
        left = self._kept(caller, listed_at, made) is not None

        if self.anyone_changes:  # nobody's got there first
            assert (nobody in (200, 204), someone, left) == (True, 404, False)
            return
        assert nobody == 401
        assert someone in ((200, 204) if self.shared else (self.kept_from,))
        assert left == (not self.shared)
