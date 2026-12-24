"""The tests of a POST that creates something, from what is known of it.

A route's test class states the facts; ``Creates`` holds the tests, the same
for every route (``Notes`` in ``tests/test_creates.py`` is one). What only this
route does is a test of its own in the same class. Where one of these is not
true of a route, override it there and say why.
"""

from typing import Any, ClassVar

from fastapi.testclient import TestClient
import pytest

Body = dict[str, Any]


# Each asks in turn, so the same reads repeat from call to call. Said of each
# test, not the class: what a route's class adds is held to the gate.
in_turn = pytest.mark.queryspy(allow_n_plus_one=True)


class Creates:
    """State the facts by hand: read from the route's own schema, they would
    change with it and catch nothing."""

    path: ClassVar[str]
    # The least it takes: without any one of these it refuses.
    needs: ClassVar[Body]
    # What may be left out, each at a value that is not its default.
    takes: ClassVar[Body] = {}
    # Values it refuses, each put over ``needs``.
    refuses: ClassVar[tuple[Body, ...]] = ()
    # Where what was made shows, if not at ``path``.
    listed_at: ClassVar[str] = ""
    id_key: ClassVar[str] = "id"
    # Whether signing in is not asked for, to make one or to read them all.
    anyone_makes: ClassVar[bool] = False
    anyone_reads: ClassVar[bool] = False

    @pytest.fixture
    def caller(self, authenticated_client: TestClient) -> TestClient:
        """Who may create one. Override it where that takes more."""
        return authenticated_client

    @in_turn
    def test_what_is_created_reads_back_as_sent(self, caller: TestClient) -> None:
        sent = self.needs | self.takes

        made = self._made(caller, sent)

        kept = self._listed(caller).get(made[self.id_key])
        assert kept is not None, "created, and not listed"
        for told in (made, kept):
            assert {name: told.get(name) for name in sent} == sent

    @in_turn
    def test_it_takes_what_it_needs_and_no_less(self, caller: TestClient) -> None:
        less = [
            {k: v for k, v in self.needs.items() if k != name} for name in self.needs
        ]
        bad = less + [self.needs | wrong for wrong in self.refuses]

        self._made(caller, self.needs)
        answers = [(body, caller.post(self.path, json=body)) for body in bad]

        assert [body for body, a in answers if a.status_code not in (400, 422)] == []

    @in_turn
    def test_signed_out_nobody_makes_or_lists_one(self, caller: TestClient) -> None:
        pytest.importorskip("app.models.user")
        del caller.headers["Authorization"]

        made = caller.post(self.path, json=self.needs)
        listed = caller.get(self.listed_at or self.path)

        assert made.status_code == (201 if self.anyone_makes else 401)
        assert listed.status_code == (200 if self.anyone_reads else 401)

    @in_turn
    def test_nobody_else_is_shown_it(self, caller: TestClient) -> None:
        pytest.importorskip("app.models.user")
        from tests._bearer import bearer

        made = self._made(caller, self.needs)
        # Someone the suite seeds (``KNOWN_OWNER_IDS``).
        caller.headers.update(bearer("owner999@test.local"))

        assert (made[self.id_key] in self._listed(caller)) == self.anyone_reads

    def _made(self, caller: TestClient, body: Body) -> Body:
        answer = caller.post(self.path, json=body)
        assert answer.status_code == 201, answer.text
        return answer.json()

    def _listed(self, caller: TestClient) -> dict[Any, Body]:
        """What the caller is shown, by id."""
        answer = caller.get(self.listed_at or self.path)
        assert answer.status_code == 200, answer.text
        told = answer.json()
        rows = told if isinstance(told, list) else told["items"]
        return {row[self.id_key]: row for row in rows}
