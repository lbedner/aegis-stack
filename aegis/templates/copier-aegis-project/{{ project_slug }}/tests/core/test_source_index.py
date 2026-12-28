"""The project's source as one index (``source_index``): each file parsed
once per change, whoever reads it, with what it imports and the component
a core client fronts, read without importing it."""

from collections import Counter
from pathlib import Path

import pytest

from app.core import ownership, source_index
from app.core.ontology import calls
from app.services.system import patterns, service_parts, service_patterns
from tests._files import write_tree

FILES = {
    "app/__init__.py": "",
    "app/core/__init__.py": "",
    "app/core/cache.py": "from app.core.constants import ComponentName\n"
    "FRONTS = ComponentName.CACHE\n",
    "app/core/storage.py": 'FRONTS = "storage"\n',
    "app/services/notes/__init__.py": "",
    "app/services/notes/store.py": (
        "from typing import TYPE_CHECKING\n"
        "from app.core import cache\n"
        "from . import helpers\n"
        "from ..other.api import call\n"
        "if TYPE_CHECKING:\n"
        "    from app.components.worker.pools import enqueue\n"
        "async def save(session):\n"
        "    import app.services.blog.models\n"
        "    return session\n"
    ),
    "app/services/notes/helpers.py": "",
    "app/services/plugin/__init__.py": (
        '"""A plugin\'s service.\n\nMore about it."""\n'
        "from app.core.constants import ServiceName\n"
        "from app.core.parts import Category\n"
        "PART_OF = ServiceName.AI\n"
        "CATEGORY = Category.DATA\n"
    ),
}


@pytest.fixture
def project(tmp_path: Path) -> Path:
    write_tree(tmp_path, FILES)
    return tmp_path


def test_a_module_lists_every_module_it_imports(project: Path) -> None:
    """Relative ones resolved, lazy and ``TYPE_CHECKING`` ones too, and a
    module imported from its package (``from app.core import cache``) by
    its own name."""
    found = source_index.at(project).get("app.services.notes.store")
    assert found is not None
    assert {
        "typing",
        "app.core.cache",
        "app.services.notes.helpers",
        "app.services.other.api",
        "app.components.worker.pools",
        "app.services.blog.models",
    } <= found.imports


def test_a_packages_relative_import_reads_from_the_package(project: Path) -> None:
    """In an ``__init__.py`` the package is the module itself: ``from .x``
    is a module in it, so what it re-exports resolves."""
    write_tree(
        project,
        {
            "app/services/notes/__init__.py": "from .helpers import tidy\n",
            "app/services/notes/helpers.py": "def tidy() -> None:\n    return None\n",
        },
    )
    index = source_index.at(project)
    assert "app.services.notes.helpers" in index.get("app.services.notes").imports
    assert source_index.resolve(index, "app.services.notes", "tidy") == (
        "app.services.notes.helpers",
        "tidy",
    )


def test_a_core_client_says_what_it_fronts_unimported(project: Path) -> None:
    index = source_index.at(project)
    assert index.get("app.core.cache").declared.fronts == "cache"
    assert index.get("app.core.storage").declared.fronts == "storage"
    assert index.get("app.services.notes.store").declared.fronts is None


@pytest.mark.parametrize("said", ["ComponentName.NO_SUCH_PART", "Other.CACHE", "12"])
def test_what_names_no_part_fronts_none(tmp_path: Path, said: str) -> None:
    write_tree(tmp_path, {"app/core/x.py": f"FRONTS = {said}\n"})

    assert source_index.at(tmp_path).get("app.core.x").declared.fronts is None


def test_a_package_says_what_it_is_part_of_and_its_concern(project: Path) -> None:
    """Read like ``FRONTS``: an owner's name, or a ``Category``'s value."""
    found = source_index.at(project).get("app.services.plugin")
    assert found.declared == source_index.Declared(part_of="ai", category="data")
    assert found.summary == "A plugin's service."


def test_a_summary_is_the_whole_first_paragraph(tmp_path: Path) -> None:
    """Not its first line: Illiana's app map gave the database "its own
    tables: what Overseer's Query keeps", cut off mid-sentence."""
    write_tree(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/db.py": '"""One\nsentence, wrapped.\n\nMore."""\n',
        },
    )
    assert source_index.at(tmp_path).get("app.db").summary == "One sentence, wrapped."


def test_what_starts_with_the_app_keeps_none_of_its_tests(project: Path) -> None:
    """They are more source than the app, and what is read is kept for as
    long as it runs: whose a test is, and the parts report, need its
    imports alone."""
    test = "tests/test_auth.py"
    write_tree(project, {test: "from app.services.auth import service\n"})
    write_tree(project, {"app/services/notes/jobs.py": "service = 1\nJOBS = []\n"})

    assert ownership.owner(test, source_index.at(project))
    assert patterns.report(service_parts.PARTS, project).instances

    for kept in (source_index._modules, source_index._texts):
        assert (project, test) not in kept


def test_each_file_is_parsed_once_whoever_reads_it(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Server map's links, the load costs' imports, Code's lookups and
    the Service pattern, asked twice: each file is parsed once."""
    parsed: list[str] = []
    parse = source_index.ast.parse

    def counted(source: str, *args: object, **kwargs: object) -> object:
        parsed.append(source)
        return parse(source, *args, **kwargs)

    monkeypatch.setattr(source_index.ast, "parse", counted)
    monkeypatch.setattr(patterns, "PROJECT_ROOT", project)
    notes = project / "app" / "services" / "notes"
    for _ in range(2):
        index = source_index.at(project)
        calls.talks_to(notes, (), index)
        index.imports_under("app.services.notes")
        index.get("app.core.cache")
        service_patterns.services()
    # The project's own core clients may be read too (what a module's
    # ``FRONTS`` says): only this tree's files are counted.
    mine = set(FILES.values())
    assert Counter(p for p in parsed if p in mine) == Counter(
        FILES[name]
        for name in (
            "app/core/cache.py",
            "app/services/notes/__init__.py",
            "app/services/notes/store.py",
            "app/services/notes/helpers.py",
            "app/services/plugin/__init__.py",
        )
    )


CLICKED = {
    "app/core/store.py": "def put(note):\n    return note\n",
    "app/services/use.py": (
        "from app.core.store import put as keep\n"
        "from app.core import store\n"
        "import os\n"
        "class Tidy:\n"
        "    async def tidy(self, note):\n"
        "        keep(note)\n"
        "        store.put(os.fspath(note))\n"
    ),
}
STORE, PUT = ("app.core.store", None), ("app.core.store", "put")


@pytest.mark.parametrize(
    ("line", "cols", "found"),
    [
        (1, (5, 18), ("app.core.store", STORE)),
        (3, (7, 8), ("os", None)),  # not the project's
        (3, (6, 9), None),
        (4, (6, 9), ("Tidy", ("app.services.use", "Tidy"))),
        (4, (5, 10), None),
        (5, (14, 17), ("tidy", None)),  # a method: not a name of the module's
        (6, (8, 11), ("keep", PUT)),
        (6, (7, 12), None),
        (7, (8, 12), ("store", STORE)),
        (7, (14, 16), ("store.put", PUT)),
        (7, (13, 17), None),
        (7, (21, 26), ("os.fspath", None)),
        (9, (0,), None),
    ],
)
def test_a_click_lands_on_the_name_under_it(
    tmp_path: Path,
    line: int,
    cols: tuple[int, ...],
    found: tuple[str, source_index.Symbol | None] | None,
) -> None:
    """From a name's first character to its last, and what it means there:
    through an import, or its module."""
    write_tree(tmp_path, CLICKED)
    index = source_index.at(tmp_path)

    for col in cols:
        assert source_index.symbol_at(index, "app/services/use.py", line, col) == (
            found
        ), col


@pytest.mark.parametrize(
    ("code", "col"),
    [
        ("def f(a): ...", 4),
        ("async def d(): ...", 10),
        ("class s: ...", 6),
        ("from m import a", 5),
    ],
)
def test_a_name_is_not_found_in_the_keyword_before_it(
    tmp_path: Path, code: str, col: int
) -> None:
    write_tree(tmp_path, {"app/one.py": f"{code}\n"})
    index = source_index.at(tmp_path)

    found = source_index.symbol_at(index, "app/one.py", 1, col)
    assert found is not None and found[0] == code[col]
    assert source_index.symbol_at(index, "app/one.py", 1, col - 2) is None


def test_a_names_places_each_show_their_line(tmp_path: Path) -> None:
    write_tree(tmp_path, CLICKED)

    found = source_index.references(source_index.at(tmp_path), PUT)

    assert [(place.path, place.line, place.text) for place in found] == [
        ("app/core/store.py", 1, "def put(note):"),
        ("app/services/use.py", 1, "from app.core.store import put as keep"),
        ("app/services/use.py", 6, "keep(note)"),
        ("app/services/use.py", 7, "store.put(os.fspath(note))"),
    ]
