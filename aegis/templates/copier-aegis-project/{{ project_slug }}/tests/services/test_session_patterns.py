"""The session pattern, read from the app's source: no transaction stays
open while a function waits on something outside the database."""

from pathlib import Path
import textwrap

import pytest

from app.services.system import patterns
from app.services.system.session_patterns import SESSION
from tests._files import write_tree

# What the functions under test call: a model, a client of our own, an
# object store with two kinds, a read, and a service that carries its session.
AROUND = {
    "app/__init__.py": "",
    "app/ask.py": """
        from pydantic_ai import Agent

        def her() -> Agent[None, str]: ...

        def pair() -> tuple[Agent[None, str], str]: ...

        async def about(text: str) -> str:
            return (await her().run(text)).output
        """,
    "app/feed.py": """
        import httpx

        class Feed:
            def __init__(self) -> None:
                self._http = httpx.AsyncClient()

            async def read(self, url: str) -> str:
                return (await self._http.get(url)).text

            async def named(self) -> str:
                return "feed"

        async def read_feed(url: str) -> str:
            async with httpx.AsyncClient() as client:
                return (await client.get(url)).text
        """,
    "app/store.py": """
        import asyncio
        import boto3

        class Store:
            async def get(self, key: str) -> bytes: ...

        class Disk(Store):
            async def get(self, key: str) -> bytes:
                return b""

        class Bucket(Store):
            def __init__(self) -> None:
                self._s3 = boto3.client("s3")

            def _get(self, key: str) -> bytes:
                return self._s3.get_object(Key=key)

            async def get(self, key: str) -> bytes:
                return await asyncio.to_thread(self._get, key)

        def store() -> Store: ...
        """,
    "app/sdk.py": """
        import asyncio
        from typing import Any
        import resend

        class Sdk:
            async def _call(self, method: Any, **kwargs: Any) -> Any:
                return await asyncio.to_thread(lambda: method(**kwargs))

            async def positions(self) -> Any:
                return await self._call(self.x)

        def sdk() -> Any:
            from app.sdk import Sdk

            return Sdk()

        async def send(params) -> None:
            await asyncio.to_thread(resend.Emails.send, params)
        """,
    "app/queries.py": """
        async def rows(db, given=None):
            return await db.exec("select 1")

        async def kept(db):
            await db.exec("insert")
            await db.commit()
        """,
    "app/service.py": """
        class Notes:
            def __init__(self, db) -> None:
                self.db = db

            async def all(self):
                return await self.db.exec("select 1")
        """,
    "app/names.py": 'ASK = "app.ask"\n',
}
HEAD = """
import asyncio
import httpx
from app.ask import about, her, pair
from app.core.concurrency import background
from app.core.db import get_async_session, release_lock
from app.core.discovery import optional
from app.feed import Feed, read_feed
from app.names import ASK
from app.queries import kept, rows
from app.sdk import Sdk, sdk, send
from app.service import Notes
from app.store import store
"""


def _waits(root: Path, *functions: str) -> dict[str, list[int]]:
    """The lines each of ``functions`` waits on with its transaction open,
    counted from its ``def``, by name; those that break nothing left out."""
    source = HEAD + "\n".join(textwrap.dedent(f).strip() + "\n" for f in functions)
    files = {p: textwrap.dedent(s) for p, s in AROUND.items()}
    write_tree(root, files | {"app/under_test.py": source})
    (rule,) = patterns.report(SESSION, root).rules
    return {
        i.target.qualname: [line - i.target.source.line for line in i.target.lines]
        for i in rule.violations
        if i.target.path == "app/under_test.py"
    }


def test_the_rule_holds_a_change() -> None:
    assert all(rule.gate for rule in SESSION.rules)


@pytest.mark.parametrize(
    "wait",
    [
        "await her().run('hi')",
        "await about('hi')",
        "await read_feed('u')",
        "await Feed().read('u')",
        "await store().get('k')",
        "await asyncio.gather(*(read_feed(u) for u in 'ab'))",
        "await asyncio.wait_for(read_feed('u'), 5)",
        "await httpx.AsyncClient().get('u')",
        "await Sdk().positions()",
        "await sdk().positions()",
        "agent, name = pair(); await agent.run('hi')",
        "async with setup.agent.run_stream_events('hi') as events: ...",
        "await send({})",
        "ask = optional(ASK, 'about'); await ask('hi')",
    ],
)
def test_a_wait_after_a_read_is_flagged_at_its_line(wait: str, tmp_path: Path) -> None:
    """A model, a page, our own client, a bucket: directly, through a
    function, all at once, or one only some stacks have."""
    source = f"""
        async def ask_about(db):
            await rows(db)
            {wait}
        """
    assert _waits(tmp_path, source) == {"ask_about": [2]}


@pytest.mark.parametrize(
    "between", ["await release_lock(db)", "await db.commit()", "await kept(db)"]
)
def test_released_first_it_is_not(between: str, tmp_path: Path) -> None:
    """By name, by a commit, or by a function that commits."""
    source = f"""
        async def ask_about(db):
            await rows(db)
            {between}
            await about("hi")
        """
    assert _waits(tmp_path, source) == {}


@pytest.mark.parametrize(
    "body",
    [
        "await about('hi'); await rows(db)",
        "await rows(db); background(about('hi'))",
        "await rows(db); await Feed().named()",
        "await rows(db); about = str; about('hi')",
        "page = await httpx.AsyncClient().get('u'); await rows(db); "
        "await rows(db, page.json())",
    ],
)
def test_nothing_waited_on_while_open_is_not(body: str, tmp_path: Path) -> None:
    """The wait before the read, work handed off, a method of a client that
    asks nothing, and a name that is something else here."""
    assert _waits(tmp_path, f"async def ask_about(db):\n    {body}") == {}


def test_the_caller_that_holds_it_is_flagged_not_the_one_it_calls(
    tmp_path: Path,
) -> None:
    """Handed a session it has not read with, a function waits on nothing
    of its own: its caller's read is what is open."""
    reader = """
        async def ask_about(db):
            await rows(db)
            await says(db)
        """
    waiter = """
        async def says(db):
            await about("hi")
            await rows(db)
        """
    assert _waits(tmp_path, reader, waiter) == {"ask_about": [2]}


def test_a_function_that_releases_what_it_is_handed_clears_its_caller(
    tmp_path: Path,
) -> None:
    reader = """
        async def ask_about(db):
            await rows(db)
            await says(db)
        """
    waiter = """
        async def says(db):
            await release_lock(db)
            await about("hi")
        """
    assert _waits(tmp_path, reader, waiter) == {}


# The lines that wait with it open, counted from the ``def``, by what the
# session or the wait is followed through.
FLAGGED = {
    "a session a service carries": (
        [2],
        """
        async def ask_about(svc: Notes):
            await svc.all()
            await about("hi")
        """,
    ),
    "a handler, and finally": (
        [4, 6],
        """
        async def ask_about(db):
            try:
                return await rows(db)
            except ValueError:
                await about("why")
            finally:
                await about("done")
        """,
    ),
    "a return inside one defined here, which ends only it": (
        [5],
        """
        async def ask_about(db):
            async def one(url):
                if url:
                    return await rows(db)
            await one("u")
            await about("hi")
        """,
    ),
    "a local that is what its annotation says": (
        [3],
        """
        async def ask_about(db, feeds):
            feed: Feed = feeds["a"]
            await rows(db)
            await feed.read("u")
        """,
    ),
    "a session it opens itself, to where it closes": (
        [3],
        """
        async def ask_about():
            async with get_async_session() as db:
                await rows(db)
                await about("inside")
            await about("outside")
        """,
    ),
    "one defined inside, read where it is called": (
        [3],
        """
        async def ask_about(db):
            async def one(url):
                await rows(db)
                return await read_feed(url)
            await asyncio.gather(*(one(url) for url in "ab"))
        """,
    ),
    "a second session, which does not hide the first": (
        [3],
        """
        async def ask_about(db):
            await rows(db)
            async with get_async_session() as own:
                await about("hi")
        """,
    ),
    "a loop, whose next pass holds what the last read": (
        [2],
        """
        async def ask_about(db, urls):
            for url in urls:
                page = await read_feed(url)
                await rows(db)
        """,
    ),
}


@pytest.mark.parametrize(("lines", "source"), FLAGGED.values(), ids=FLAGGED)
def test_it_is_followed_through(lines: list[int], source: str, tmp_path: Path) -> None:
    assert _waits(tmp_path, source) == {"ask_about": lines}


# Correct code, each in the shape it is most naturally written.
CORRECT = {
    "a release inside try, then a fallback": """
        async def f(db):
            await rows(db)
            try:
                await release_lock(db)
                page = await read_feed("u")
            except httpx.HTTPError:
                page = await read_feed("v")
            await about(page)
        """,
    "a break out of the session's with": """
        async def f(urls):
            for url in urls:
                async with get_async_session() as db:
                    if await rows(db):
                        break
            await about("hi")
        """,
    "a continue out of it": """
        async def f(urls):
            for url in urls:
                await about(url)
                async with get_async_session() as db:
                    if await rows(db):
                        continue
        """,
    "a web session read for an argument": """
        async def f(request):
            await about(request.session.get("user_id"))
        """,
    "a client closed": """
        async def f(db, client: httpx.AsyncClient):
            await rows(db)
            await client.aclose()
        """,
    "a page parsed on a thread": """
        async def f(db, page: httpx.Response):
            await rows(db)
            await asyncio.to_thread(parse, page)

        def parse(page: httpx.Response):
            return page.json()
        """,
    "a transaction begun and committed by with": """
        async def f(db):
            async with db.begin():
                await rows(db)
            await about("hi")
        """,
    "a loop left only by its break": """
        async def f(db):
            await rows(db)
            while True:
                await release_lock(db)
                page = await read_feed("u")
                if page:
                    break
            await about(page)
        """,
    "a commit in finally, after a return": """
        async def f(db):
            await g(db)
            await about("hi")

        async def g(db):
            try:
                return await rows(db)
            finally:
                await db.commit()
        """,
    "a session of something else": """
        async def f(chat: ChatSession):
            async with get_async_session() as db:
                await rows(db, chat)
            await about("hi")
        """,
    "every case releasing": """
        async def f(db, kind):
            await rows(db)
            match kind:
                case "a":
                    await release_lock(db)
                case _:
                    await db.commit()
            await about("hi")
        """,
    "a job queued": """
        async def f(db):
            await rows(db)
            await start_job("n", "task", (), lambda report: about("hi"))
        """,
}


@pytest.mark.parametrize("source", CORRECT.values(), ids=CORRECT)
def test_correct_code_is_not_flagged(source: str, tmp_path: Path) -> None:
    assert _waits(tmp_path, source) == {}


def test_a_function_that_opens_sessions_is_not_one(tmp_path: Path) -> None:
    """Handed what opens a session, it holds none until it opens one."""
    source = """
        async def ask_about(open_session: Callable[[], Context[AsyncSession]]):
            async with open_session() as db:
                await rows(db)
            await told(open_session)
            await about("hi")
        """
    told = """
        async def told(open_session: Callable[[], Context[AsyncSession]]):
            async with open_session() as db:
                await rows(db)
        """
    assert _waits(tmp_path, source, told) == {}


def test_a_way_that_returned_holds_nothing(tmp_path: Path) -> None:
    """Either way out of a branch counts, but not one already left by."""
    returned = """
        async def returned(db, known):
            if known:
                return await rows(db)
            await about("hi")
        """
    either = """
        async def either(db, known):
            if known:
                await rows(db)
            await about("hi")
        """
    assert _waits(tmp_path, returned, either) == {"either": [3]}
