"""The Overseer Tests page: the project's tests by the part they cover, and
in each part the weak ones, with what is wrong and where."""

from collections.abc import Callable, Generator
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.core.source_tests import ADVICE, Weak
from app.services.system.models import ComponentStatus
from app.services.system.ui import get_component_title, registry_key
from tests._suites import SOUND, WEAK, serve
from tests.web.dom import one, table_text, text
from tests.web.overseer import page_html, sign_in, status_with

PAGE = "/overseer/tests"
AUTH = get_component_title(registry_key("services", "auth"))
SERVER = get_component_title(registry_key("components", "backend"))


@pytest.fixture
def client(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> Generator[TestClient]:
    backend = ComponentStatus(name="backend", message="Running")
    sign_in(app, monkeypatch, status_with(backend))
    with TestClient(app) as client:
        yield client


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    """The page's project: the files given, and no others."""
    return lambda files: serve(monkeypatch, tmp_path, files)


def _parts(html: str) -> dict[str, tuple[str, str, str]]:
    """Each part's files, tests and weak tests, by its name."""
    rows = table_text(html, "#test-parts table")
    return {row["Part"]: (row["Files"], row["Tests"], row["Weak"]) for row in rows}


def test_each_part_has_its_tests_the_weakest_first(
    client: TestClient, project: Callable[..., None]
) -> None:
    """A test is the part's whose code it imports; one that is no one
    part's comes last, however weak."""
    project(
        {
            "tests/test_main.py": "import app.components.backend.main\n" + SOUND,
            "tests/test_sign_in.py": WEAK,
            "tests/test_auth_more.py": "import app.services.auth.models\n" + SOUND,
            "tests/test_any.py": WEAK.replace("app.services.auth", "x"),
        }
    )

    parts = _parts(page_html(client, PAGE))

    assert list(parts)[:2] == [AUTH, SERVER]
    assert parts[AUTH] == ("2", "2", "1")
    assert parts[SERVER] == ("1", "1", "None")
    assert [row for name, row in parts.items() if name.startswith("No one part")] == [
        ("1", "1", "1")
    ]


def test_a_part_opens_to_its_weak_tests(
    client: TestClient, project: Callable[..., None]
) -> None:
    """What is wrong, what to do, and each test at its line. A part with
    none has nothing to open."""
    project(
        {
            "tests/test_sign_in.py": WEAK,
            "tests/test_main.py": "import app.components.backend.main\n" + SOUND,
        }
    )

    todo = text(one(page_html(client, PAGE), "[data-detail] [data-todo]"))

    advice = ADVICE[Weak.EITHER_WAY]
    for said in (advice.fault, advice.why, advice.action):
        assert said in todo
    assert "tests/test_sign_in.py:3 test_up" in todo


def test_a_part_opens_to_the_tests_its_classes_are_handed(
    client: TestClient, project: Callable[..., None]
) -> None:
    """Said once for a base, with each class at its line: ``Creates``'."""
    classes = "".join(f"class Test{name}(Creates): ...\n" for name in ("Goal", "Bill"))
    project(
        {
            "tests/_creates.py": "class Creates:\n    def test_reads_back(self): ...\n",
            "tests/test_sign_in.py": "import app.services.auth.service\n"
            "from tests._creates import Creates\n" + classes,
        }
    )
    html = page_html(client, PAGE)

    said = text(one(html, "[data-detail] [data-todo]"))

    assert _parts(html)[AUTH] == ("1", "2", "None")
    assert "Creates (2)" in said and "Reads back." in said
    for place in ("test_sign_in.py:3 TestGoal", "test_sign_in.py:4 TestBill"):
        assert place in said


def test_a_test_is_read_again_once_edited(
    client: TestClient, project: Callable[..., None]
) -> None:
    """Nothing reloads for a test, so the page looks for itself."""
    project({"tests/test_sign_in.py": WEAK})
    assert _parts(page_html(client, PAGE))[AUTH][-1] == "1"

    project({"tests/test_sign_in.py": WEAK.replace("in [200, 503]", "== 200")})

    assert _parts(page_html(client, PAGE))[AUTH][-1] == "None"


def test_a_build_without_its_tests_says_so(
    client: TestClient, project: Callable[..., None]
) -> None:
    project({})

    assert "No tests in this build" in page_html(client, PAGE)


def test_it_is_in_the_sidebar_and_no_longer_a_pattern(client: TestClient) -> None:
    link = one(page_html(client, PAGE), '#overseer-nav a[aria-current="page"]')

    assert (link.get("title"), link.get("href")) == ("Tests", PAGE)
    assert client.get("/overseer/patterns/test").status_code == 404
