"""What a test file's source says of its tests: which are weak, and where."""

import textwrap

import pytest

from app.core.source_tests import Weak, cases

WEAK = [
    (
        Weak.REPEATS,
        [2, 6],
        """
        def test_total(ledger):
            found = ledger.month(3)
            assert found.total == 12

        def test_count(ledger):
            found = ledger.month(3)
            assert found.count == 2
        """,
    ),
    (
        Weak.ONE_TABLE,
        [2, 5, 8],
        """
        def test_a_beta():
            assert tag("1b1") == "1-beta1"

        def test_an_alpha():
            assert tag("1a1") == "1-alpha1"

        def test_a_dev():
            assert tag("1dev") == "1-dev"
        """,
    ),
    (
        Weak.ECHO,
        [2],
        """
        def test_a_plan_keeps_its_size():
            plan = Plan(size=3, name="big")
            assert plan.size == 3
            assert plan.name == "big"
        """,
    ),
    (
        Weak.EITHER_WAY,
        [4, 8, 13],
        """
        def test_health(client):
            answer = client.get("/health")
            assert answer.status_code in [200, 503]

        def test_updates(run):
            done = run("update")
            assert done.returncode == 0 or "current" in done.stdout

        def test_cleans_up(run):
            done = run("update")
            if done.returncode == 0:
                assert not backups()
                assert not leftovers()
        """,
    ),
    (
        Weak.ANY_WORD,
        [4, 5],
        """
        def test_adds(run):
            out = run("add worker")
            assert "redis" in out or "added" in out.lower()
            assert any(word in out for word in ["done", "ready"])
        """,
    ),
    (
        Weak.NAMES_ITSELF,
        [2],
        """
        def test_backends():
            from app.names import Backends

            assert Backends.ARQ.value == "arq"
            assert Backends.TASKIQ == "taskiq"
        """,
    ),
    (
        Weak.MOCKS_REDIS,
        [3],
        """
        async def test_marks_busy():
            redis = AsyncMock()
            await mark_busy(redis)
            redis.set.assert_called_once()
        """,
    ),
]

FINE = {
    "the same setup, another call": """
        def test_march(ledger):
            assert ledger.month(3).total == 12

        def test_the_year(ledger):
            assert ledger.year().total == 90
        """,
    "a pair is not yet a table": """
        def test_a_beta():
            assert tag("1b1") == "1-beta1"

        def test_an_alpha():
            assert tag("1a1") == "1-alpha1"
        """,
    "a default, or what was made of the input": """
        def test_a_plan_starts_small():
            plan = Plan(name=" big ")
            assert plan.size == 1
            assert plan.name == "big"
        """,
    "refusals, and the outcome a table row expects": """
        @pytest.mark.parametrize("status_code", [200, 404])
        def test_reads(client, status_code):
            answer = client.get("/notes/1")
            assert client.post("/notes").status_code in (401, 403)
            assert answer.status_code == status_code
            if status_code == 200:
                assert answer.json()
        """,
    "either of two successes": """
        def test_saves(client):
            answer = client.put("/notes/1")
            assert answer.status_code == 200 or answer.status_code == 201
        """,
    "more said than what went in": """
        def test_a_plan_is_known_by_its_name():
            plan = Plan(name="big")
            assert plan.name == "big" == plan.label
        """,
    "one word, whichever stream carries it": """
        def test_refuses(run):
            done = run("update --to old")
            assert "downgrade" in done.stdout or "downgrade" in done.stderr
        """,
    "constants held to each other": """
        def test_the_modal_reads_inside_the_watch():
            assert REFRESH_SECONDS < WATCH_SECONDS
        """,
    "a constant read off what code made": """
        def test_an_engine_is_had_by_its_name():
            assert engine("llamacpp").NAME == "llamacpp"
        """,
    "a redis that fails, which the fake cannot": """
        async def test_a_redis_down_is_no_error():
            redis = AsyncMock()
            redis.set.side_effect = ConnectionError
            await mark_busy(redis)
        """,
    "a redis made failing": """
        async def test_a_redis_down_is_no_error():
            redis = AsyncMock(get=AsyncMock(side_effect=ConnectionError))
            await mark_busy(redis)
        """,
    "one call of a redis that is not a mock": """
        async def test_closing_closes_it(store, redis_fake):
            redis_fake.aclose = AsyncMock()
            await store.aclose()
            redis_fake.aclose.assert_awaited_once()
        """,
}


def _found(source: str) -> list[tuple[Weak, int]]:
    return [f for case in cases(textwrap.dedent(source)) for f in case.weak]


@pytest.mark.parametrize(
    ("weak", "lines", "source"), WEAK, ids=[row[0].value for row in WEAK]
)
def test_a_weak_test_is_known_and_where(
    weak: Weak, lines: list[int], source: str
) -> None:
    assert _found(source) == [(weak, line) for line in lines]


def test_every_weakness_has_its_example() -> None:
    assert [row[0] for row in WEAK] == list(Weak)


@pytest.mark.parametrize("source", FINE.values(), ids=FINE.keys())
def test_a_sound_test_near_one_is_left_alone(source: str) -> None:
    assert _found(source) == []


def test_only_what_pytest_collects_is_a_test() -> None:
    """A method of a class is one, by its class; a helper is not."""
    source = """
        def test_a(): ...

        def helper(): ...

        class TestB:
            def test_c(self): ...

        class Helper:
            def test_d(self): ...
        """
    found = [case.name for case in cases(textwrap.dedent(source))]
    assert found == ["test_a", "TestB.test_c"]


def test_a_class_handed_tests_says_whose() -> None:
    """The base may be in another file: who reads the suite follows it."""
    source = textwrap.dedent("""
        class TestNotes(Creates):
            path = "/notes"

            def test_its_own(self):
                assert notes()

        class Facts(Creates):
            path = "/facts"
        """)

    assert [(c.name, c.line, c.base) for c in cases(source)] == [
        ("TestNotes", 2, "Creates"),
        ("TestNotes.test_its_own", 5, ""),
    ]
