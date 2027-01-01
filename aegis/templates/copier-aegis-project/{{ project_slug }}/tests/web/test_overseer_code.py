"""Overseer > Code (``overseer_code``): the project's source, read-only, as
a tree of folders and one file open beside it."""

import asyncio
import contextlib
import os
from pathlib import Path
import threading

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pygments
import pytest

from app.components.web_frontend import overseer_code
from app.components.web_frontend.rendering import with_query
from app.core.config import settings
from app.core.constants import AppEnv
from app.services.system.models import ComponentStatus
from tests._files import write_tree
from tests.web.conftest import HX
from tests.web.dom import none, one, select, text
from tests.web.overseer import CACHE, page_html, reported_only, sign_in, status_with

PAGE = "/overseer/code"
SYMBOL = overseer_code.SYMBOL
HIDDEN = "SECRET_KEY=hunter2"
# A project: its source, and what the tree never shows.
FILES = {
    "app/main.py": "import os\n\n\ndef main():\n    return os.getcwd()\n",
    "app/core/config.py": "DEBUG = True\n",
    "docs/index.md": "# Docs\n",
    "Dockerfile": "FROM python\n",
    ".env": HIDDEN,
    ".git/config": HIDDEN,
    "app/__pycache__/main.cpython-313.pyc": HIDDEN,
    "node_modules/x/index.js": HIDDEN,
    "data/app.db": HIDDEN,
    "traefik/acme.json": HIDDEN,
    "backups/prod/20261104/files/app/main.py": HIDDEN,
}


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    write_tree(tmp_path, FILES)
    monkeypatch.setattr(overseer_code, "PROJECT_ROOT", tmp_path)
    return tmp_path


@pytest.fixture
def client(app: FastAPI, monkeypatch: pytest.MonkeyPatch, project: Path) -> TestClient:
    monkeypatch.setattr(settings, "APP_ENV", AppEnv.DEV)
    reported_only(monkeypatch)
    auth = ComponentStatus(name="auth", message="ok")
    sign_in(app, monkeypatch, status_with(CACHE, services=[auth]))
    return TestClient(app)


def _tree(html: str) -> list[str]:
    return [a.get("data-path") for a in select(html, "[data-code-tree] a")]


def test_the_sidebar_leads_to_it(client: TestClient) -> None:
    link = one(page_html(client, "/overseer"), f'#overseer-nav a[href="{PAGE}"]')
    assert text(link) == "Code"


def test_the_tree_is_the_source_and_nothing_else(client: TestClient) -> None:
    """Folders first, then files, by name; never a hidden file (``.env``),
    a generated or installed one, data, or what is not source."""
    html = page_html(client, PAGE)
    assert _tree(html) == [
        "app/core/config.py",
        "app/main.py",
        "docs/index.md",
        "Dockerfile",
    ]
    assert HIDDEN not in html
    # Each file after its type's icon, as a knowledge base's drawer shows it.
    icons = [
        i.get("data-file-type")
        for i in select(html, "[data-code-tree] a [data-file-type]")
    ]
    assert icons == ["python", "python", "markdown", "docker"]
    folders = [text(s) for s in select(html, "[data-code-tree] summary")]
    assert folders == ["app", "core", "docs"]


def test_a_folder_it_cannot_open_is_left_out(
    client: TestClient, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A deploy's certificates are the host user's, mode 600: one folder the
    webserver cannot open is no reason to lose the page, or the index."""
    write_tree(project, {"locked/inside.py": "x = 1\n"})
    opened = os.scandir

    def scandir(path: str | os.PathLike[str]) -> object:
        if Path(path).name == "locked":
            raise PermissionError(13, "Permission denied", str(path))
        return opened(path)

    monkeypatch.setattr(overseer_code.os, "scandir", scandir)
    told: list[tuple[object, ...]] = []
    monkeypatch.setattr(overseer_code.logger, "info", lambda *a: told.append(a))
    listed = _tree(page_html(client, PAGE))
    assert "app/main.py" in listed
    assert "locked/inside.py" not in listed
    overseer_code.tree()
    assert sum("locked" in str(a) for a in told) == 1, "said once a process"
    overseer_code.warm()


@pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() == 0,
    reason="needs a user a folder's mode can stop",
)
def test_a_path_through_a_folder_it_cannot_open_is_not_shown(project: Path) -> None:
    """Asked for by name, as a stale link would: ``pathlib`` raises on a
    folder it cannot enter until 3.14."""
    write_tree(project, {"locked/inside.py": "x = 1\n"})
    (project / "locked").chmod(0)
    try:
        assert not overseer_code.shown("locked/inside.py")
    finally:
        (project / "locked").chmod(0o700)


def test_a_file_opens_beside_the_tree_numbered_and_highlighted(
    client: TestClient,
) -> None:
    html = page_html(client, f"{PAGE}?file=app/main.py")
    pane = one(html, "#code-file")
    assert "app/main.py" in text(pane)
    assert "def" in [text(k) for k in select(pane, ".highlight .k")]
    # Every line has an address a traceback or a log can link to.
    one(pane, '[id="L-4"]')
    # Its folder open in the tree, and its link marked.
    link = one(html, '[data-code-tree] a[data-path="app/main.py"]')
    assert link.get("aria-current") == "page"
    opened = [
        text(d.find("summary")) for d in select(html, "[data-code-tree] details[open]")
    ]
    assert opened == ["app"]


def test_the_tree_and_the_file_scroll_and_the_page_does_not(
    client: TestClient,
) -> None:
    """Like Chat: the view fills the screen below its header, and each pane
    scrolls on its own."""
    html = page_html(client, f"{PAGE}?file=app/main.py")
    view = one(html, ".overseer-fill")
    for pane in (one(view, "[data-code-tree]"), one(view, "#code-file")):
        assert "overflow-auto" in pane.get("class").split()


def test_a_file_can_be_jumped_to_by_name(client: TestClient) -> None:
    """Every file the tree has, offered as the viewer types (``Cmd-P``
    focuses it); picking one swaps the file as a click in the tree does."""
    html = page_html(client, PAGE)
    jump = one(html, "[data-code-jump]")
    offered = [
        o.get("value") for o in select(html, f"datalist#{jump.get('list')} option")
    ]
    assert offered == _tree(html)
    form = jump.getparent()
    assert form.get("hx-target") == "#code-file"
    assert jump.get("name") == overseer_code.FILE


def test_the_file_says_which_build_it_is_from(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """In dev the files are the working tree; deployed, the build's commit."""
    url = f"{PAGE}?file=app/main.py"
    assert "working tree" in text(one(page_html(client, url), "#code-file"))
    # Deployed, the source shows only where someone signs in (``exposure``).
    monkeypatch.setattr(settings, "AUTH_ENABLED", True)
    monkeypatch.setattr(settings, "BUILD_ID", "abc1234")
    assert "at abc1234" in text(one(page_html(client, url), "#code-file"))


def test_a_click_in_the_tree_swaps_only_the_file(client: TestClient) -> None:
    link = one(page_html(client, PAGE), '[data-code-tree] a[data-path="app/main.py"]')
    assert link.get("href") == with_query(PAGE, file="app/main.py")
    assert link.get("hx-target") == link.get("hx-select") == "#code-file"
    # The swap is the file alone: the tree is not walked into the answer.
    swap = client.get(link.get("href"), headers=HX | {"HX-Target": "code-file"}).text
    one(swap, "#code-file .highlight")
    none(swap, "[data-code-tree]")


@pytest.mark.parametrize(
    "path",
    [".env", "data/app.db", "traefik/acme.json", "../outside.py", "/etc/hosts.py"],
)
def test_only_what_the_tree_shows_can_be_opened(
    client: TestClient, project: Path, path: str
) -> None:
    (project.parent / "outside.py").write_text(HIDDEN)
    html = page_html(client, f"{PAGE}?file={path}")
    one(html, "#code-file [data-code-missing]")
    assert HIDDEN not in html


@pytest.mark.parametrize(
    "source",
    [b"x = 1\n" * (overseer_code.MAX_BYTES // 6 + 1), b"caf\xe9 = 1\n"],
    ids=["too large", "not UTF-8"],
)
def test_a_file_nobody_reads_here_says_so(
    client: TestClient, project: Path, source: bytes
) -> None:
    """Listed in the tree, opened as one it cannot show."""
    (project / "app" / "odd.py").write_bytes(source)
    html = page_html(client, f"{PAGE}?file=app/odd.py")
    assert "app/odd.py" in _tree(html)
    one(html, "#code-file [data-code-missing]")


def test_a_link_out_of_the_project_is_not_followed(
    client: TestClient, project: Path
) -> None:
    (project.parent / "outside.py").write_text(HIDDEN)
    (project / "app" / "escape.py").symlink_to(project.parent / "outside.py")
    html = page_html(client, f"{PAGE}?file=app/escape.py")
    assert "app/escape.py" not in _tree(html)
    assert HIDDEN not in html


@pytest.mark.parametrize(
    ("env", "turned_on", "there"),
    [
        (AppEnv.PROD, False, False),
        (AppEnv.PROD, True, True),
        # What the rest of the app reads as dev (``settings.is_dev``).
        ("local", False, True),
    ],
)
def test_off_outside_dev_until_it_is_turned_on(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    env: str,
    turned_on: bool,
    there: bool,
) -> None:
    """The source is a map of the app: outside dev, an admin turns it on.
    Off, its page, its link and its names are all gone."""
    monkeypatch.setattr(settings, "APP_ENV", env)
    monkeypatch.setattr(settings, "OVERSEER_CODE_ENABLED", turned_on)
    monkeypatch.setattr(settings, "AUTH_ENABLED", True)  # see ``exposure``
    status = 200 if there else 404

    links = select(page_html(client, "/overseer"), f'#overseer-nav a[href="{PAGE}"]')
    symbol = with_query(SYMBOL, file="app/main.py", line="5", col="11")

    assert len(links) == there
    assert client.get(PAGE).status_code == status
    assert client.get(symbol).status_code == status


# A service's files, spread over the project, and the cache's (whose page,
# and so its files, is named redis).
SPREAD = (
    "app/services/auth/service.py",
    "app/components/web_frontend/overseer_auth.py",
    "tests/services/auth/test_service.py",
)
REDIS = "app/components/web_frontend/overseer_redis.py"


def _add(project: Path, *paths: str) -> None:
    # Each imports auth's service: a test is its owner's by what it tests.
    write_tree(project, dict.fromkeys(paths, "from app.services.auth import service\n"))


def test_a_component_or_service_keeps_only_its_files_and_their_folders(
    client: TestClient, project: Path
) -> None:
    """How spread out it is: its files wherever they are, every folder down
    to them open, and how many files in how many folders."""
    _add(project, *SPREAD, REDIS)
    html = page_html(client, with_query(PAGE, owner="auth"))
    assert sorted(_tree(html)) == sorted(SPREAD)
    assert not select(html, "[data-code-tree] details:not([open])")
    assert text(one(html, "[data-code-spread]")) == "3 files in 3 folders"
    # A component's files go by its page's name too.
    assert _tree(page_html(client, with_query(PAGE, owner="cache"))) == [REDIS]


def test_every_component_and_service_is_a_choice(client: TestClient) -> None:
    html = page_html(client, PAGE)
    form = one(html, "#code-scope")
    assert form.get("hx-target") == "#code-view"
    owners = [i.get("value") for i in select(form, "input[name=owner]")]
    assert owners == ["", "cache", "auth"]


def test_the_path_above_the_file_scopes_the_tree_to_a_folder(
    client: TestClient,
) -> None:
    html = page_html(client, f"{PAGE}?file=app/core/config.py")
    crumbs = select(one(html, "#code-file"), "[data-code-crumb]")
    assert [text(a) for a in crumbs] == ["app", "core"]
    assert crumbs[1].get("href") == with_query(
        PAGE, file="app/core/config.py", folder="app/core"
    )
    assert crumbs[1].get("hx-target") == "#code-view"
    scoped = page_html(client, crumbs[1].get("href"))
    assert _tree(scoped) == ["app/core/config.py"]


def test_the_tree_keeps_its_scope_as_files_open(
    client: TestClient, project: Path
) -> None:
    _add(project, *SPREAD)
    link = one(
        page_html(client, with_query(PAGE, owner="auth")),
        f'[data-code-tree] a[data-path="{SPREAD[0]}"]',
    )
    assert link.get("href") == with_query(PAGE, file=SPREAD[0], owner="auth")


# A name defined in one module and used in another, imported both ways.
SYMBOLS = {
    "app/core/store.py": "def put(key):\n    return key\n",
    "app/services/use.py": (
        "import os\n"
        "from app.core.store import put\n"
        "from app.core import store\n"
        "\n"
        "\n"
        "def run():\n"
        "    put(1)\n"
        "    store.put(2)\n"
        "    return os.sep\n"
    ),
}


@pytest.fixture
def symbols(project: Path) -> Path:
    write_tree(project, SYMBOLS)
    return project


def _symbol(client: TestClient, path: str, line: int, col: int) -> str:
    return page_html(
        client, with_query(SYMBOL, file=path, line=str(line), col=str(col))
    )


@pytest.mark.usefixtures("symbols")
def test_a_name_leads_to_its_definition_and_every_use(client: TestClient) -> None:
    """Click ``put`` where it is called: where it is defined, and each line
    that names it, imported or through its module."""
    html = _symbol(client, "app/services/use.py", 7, 4)
    defined = one(html, "[data-symbol-definition] a")
    assert defined.get("href") == overseer_code.line_url("app/core/store.py", 1)
    used = [a.get("href") for a in select(html, "[data-symbol-references] a")]
    assert used == [
        overseer_code.line_url("app/core/store.py", 1),
        overseer_code.line_url("app/services/use.py", 2),
        overseer_code.line_url("app/services/use.py", 7),
        overseer_code.line_url("app/services/use.py", 8),
    ]
    # The same symbol reached through its module, and from its definition.
    for line, col in ((8, 10), (2, 27)):
        again = _symbol(client, "app/services/use.py", line, col)
        assert one(again, "[data-symbol-definition] a").get("href") == defined.get(
            "href"
        )
    from_def = _symbol(client, "app/core/store.py", 1, 4)
    assert len(select(from_def, "[data-symbol-references] a")) == 4


@pytest.mark.usefixtures("symbols")
def test_a_module_name_leads_to_its_file(client: TestClient) -> None:
    html = _symbol(client, "app/services/use.py", 2, 5)
    link = one(html, "[data-symbol-definition] a")
    assert link.get("href") == overseer_code.line_url("app/core/store.py", 1)


@pytest.mark.usefixtures("symbols")
def test_a_name_from_outside_the_project_says_so(client: TestClient) -> None:
    html = _symbol(client, "app/services/use.py", 9, 11)
    none(html, "[data-symbol-definition] a")
    one(html, "[data-symbol-outside]")


@pytest.mark.usefixtures("symbols")
def test_a_python_file_offers_its_names(client: TestClient) -> None:
    """Its names can be clicked (``app.js`` asks where the click was), the
    answer peeking beside the name, not in the drawer; a file that is not
    Python has none to offer."""
    pane = one(page_html(client, f"{PAGE}?file=app/services/use.py"), "#code-file")
    assert pane.get("data-code-symbol") == with_query(
        SYMBOL, file="app/services/use.py"
    )
    one(pane, "#code-peek[popover]")
    markdown = one(page_html(client, f"{PAGE}?file=docs/index.md"), "#code-file")
    assert markdown.get("data-code-symbol") is None


def test_opening_the_page_warms_the_index_and_a_swap_does_not(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    started: list[bool] = []
    monkeypatch.setattr(
        overseer_code, "warm_in_background", lambda: started.append(True)
    )
    page_html(client, PAGE)
    assert started == [True]
    client.get(
        with_query(PAGE, file="app/main.py"),
        headers=HX | {"HX-Target": overseer_code.PANE},
    )
    assert started == [True]


async def test_a_warm_up_cut_short_starts_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Warmed once a process, but one cancelled (its loop ended, as each
    test client's does) is started again, never asked for its error."""
    cut = asyncio.get_running_loop().create_task(asyncio.sleep(60))
    cut.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await cut
    monkeypatch.setattr(overseer_code, "_warming", cut)
    monkeypatch.setattr(overseer_code, "warm", lambda: None)
    overseer_code.warm_in_background()
    again = overseer_code._warming
    assert again is not None and again is not cut
    await again


@pytest.mark.usefixtures("symbols")
def test_a_click_after_warming_reads_nothing(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first click's every-use look-up reads the whole source: warming
    has read it already."""
    overseer_code.warm()

    def unread(*_: object, **__: object) -> str:
        raise AssertionError("read after warming")

    monkeypatch.setattr(Path, "read_text", unread)
    html = _symbol(client, "app/services/use.py", 7, 4)
    assert len(select(html, "[data-symbol-references] a")) == 4


def test_a_module_opens_as_its_file_or_its_package(
    client: TestClient, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A module Overseer names (a hook's, a middleware's) opens here as the
    file the tree shows; a library's has none, and none while it is off."""
    write_tree(project, {"app/core/store.py": "x = 1\n", "app/core/__init__.py": ""})
    scope = overseer_code.Scope()

    assert overseer_code.module_url("app.core.store") == scope.url("app/core/store.py")
    assert overseer_code.module_url("app.core") == scope.url("app/core/__init__.py")
    assert overseer_code.module_url("starlette.middleware.cors") is None
    monkeypatch.setattr(settings, "APP_ENV", AppEnv.PROD)
    assert overseer_code.module_url("app.core.store") is None


def test_a_frame_is_the_apps_only_when_it_is_a_file_the_tree_shows(
    client: TestClient, project: Path
) -> None:
    """A library can have an ``app`` folder of its own: only a frame in
    this project's files, as the tree shows them, is the app's."""
    write_tree(project, {"app/y.py": "x = 1\n"})
    library = 'File "/opt/venv/lib/python3.14/site-packages/foo/app/y.py", line 1, in f'
    own = f'File "{project}/app/y.py", line 1, in f'
    assert overseer_code.own_frames(library) == []
    assert [f.path for f in overseer_code.own_frames(own)] == ["app/y.py"]


def test_an_indexed_file_opens_here_by_its_full_path(
    client: TestClient, project: Path
) -> None:
    """A knowledge base names its sources by their full path on this
    server: one in the project opens in the tree, one outside it does not."""
    url = overseer_code.file_url(f"{project}/app/main.py")
    assert url and "app%2Fmain.py" in url
    assert overseer_code.file_url("/srv/docs/intro.md") is None


async def test_highlighting_a_file_does_not_block_other_requests(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch, project: Path
) -> None:
    """Pygments runs off the event loop, once per open file, so a slow
    highlight never stalls a concurrent request."""
    monkeypatch.setattr(settings, "APP_ENV", AppEnv.DEV)
    reported_only(monkeypatch)
    auth = ComponentStatus(name="auth", message="ok")
    sign_in(app, monkeypatch, status_with(CACHE, services=[auth]))

    entered = threading.Event()
    release = threading.Event()
    released_in_time = False
    calls = 0
    real_highlight = pygments.highlight

    def slow_highlight(*args: object, **kwargs: object) -> str:
        nonlocal calls, released_in_time
        calls += 1
        entered.set()
        released_in_time = release.wait(timeout=0.5)
        return real_highlight(*args, **kwargs)

    monkeypatch.setattr(pygments, "highlight", slow_highlight)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        slow = asyncio.create_task(
            http.get(
                f"{PAGE}?file=app/main.py",
                headers=HX | {"HX-Target": overseer_code.PANE},
            )
        )
        for _ in range(50):
            if entered.is_set():
                break
            await asyncio.sleep(0.01)
        assert entered.is_set(), "highlighter never ran"

        concurrent = await http.get(PAGE)
        still_highlighting = not slow.done()
        release.set()
        slow_response = await slow

    assert concurrent.status_code == 200
    assert still_highlighting, "concurrent request waited behind highlighter"
    assert released_in_time, "highlighter blocked the event loop until timeout"
    assert slow_response.status_code == 200
    assert calls == 1
    assert "def" in [text(k) for k in select(slow_response.text, ".highlight .k")]
    one(slow_response.text, '[id="L-4"]')


def test_a_minified_file_opens_plain_and_numbered(
    client: TestClient, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A single very long line (such as a minified bundle) skips Pygments,
    stays numbered at ``#L-<n>``, escapes raw HTML and explains why in the
    caption."""
    source = "var s = '<script>alert(1)</script>';" + "a" * 5_000 + "\n"
    write_tree(project, {"static/bundle.js": source})

    def fail_highlight(*_: object, **__: object) -> str:
        raise AssertionError("minified file should not be highlighted")

    monkeypatch.setattr(pygments, "highlight", fail_highlight)

    html = page_html(client, f"{PAGE}?file=static/bundle.js")
    pane = one(html, "#code-file")
    assert "not highlighted" in text(one(pane, "p")).lower()
    line = one(pane, '[id="L-1"]')
    assert text(one(line, ".linenos")) == "1"
    none(pane, ".highlight .k")
    none(pane, ".highlight .kd")
    none(pane, "script")
    assert "<script>alert(1)</script>" in text(line)
    assert one(pane, "[data-copy]").get("data-copy") == source


def test_a_file_past_the_line_cap_opens_plain_and_numbered(
    client: TestClient, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A file with more lines than the highlight cap renders plain, keeps
    every ``#L-<n>`` anchor and line number, and explains why in the
    caption."""
    monkeypatch.setattr(overseer_code, "MAX_HIGHLIGHT_LINES", 10)
    source = "\n".join(f"x_{i} = {i}" for i in range(1, 13)) + "\n"
    write_tree(project, {"app/huge.py": source})

    def fail_highlight(*_: object, **__: object) -> str:
        raise AssertionError("huge file should not be highlighted")

    monkeypatch.setattr(pygments, "highlight", fail_highlight)

    html = page_html(client, f"{PAGE}?file=app/huge.py")
    pane = one(html, "#code-file")
    caption = text(one(pane, "p")).lower()
    assert "not highlighted" in caption
    assert "12" in caption
    one(pane, '[id="L-1"]')
    last = one(pane, '[id="L-12"]')
    assert text(one(last, ".linenos")) == "12"
    assert "x_12 = 12" in text(last)
    none(pane, ".highlight .k")
