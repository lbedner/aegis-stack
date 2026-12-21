"""``ontology``'s ``source``: a name in the app's code as its source says it
now (``system.source_read``), an admin's, and only the app's own."""

from pathlib import Path

import pytest

from app.core import source_index
from app.core.config import settings
from app.core.tools import acting_as, result_data
from app.services.system import ontology_reads, source_read
from tests._files import write_tree

JOBS = (
    "from app.jobs import ServiceJob\n"
    "\n"
    "\n"
    "def _f() -> None: ...\n"
    "\n"
    "\n"
    "@cache\n"
    "def helper() -> int:\n"
    "    return 1\n"
    "\n"
    "\n"
    "JOBS = (\n"
    '    ServiceJob("read", _f),\n'
    ")\n"
)


@pytest.fixture
def index(tmp_path: Path) -> source_index.Index:
    write_tree(
        tmp_path,
        {
            "app/services/x/scheduled_jobs.py": '"""The jobs."""\n' + JOBS,
            "tests/test_x.py": "SECRET = 1\n",
        },
    )
    return source_index.at(tmp_path)


def test_a_name_reads_as_its_whole_definition(index: source_index.Index) -> None:
    """A constant over several lines, and a function with its decorator."""
    jobs = source_read.read(index, "app.services.x.scheduled_jobs.JOBS")
    assert jobs.text == 'JOBS = (\n    ServiceJob("read", _f),\n)'
    assert (jobs.path, jobs.start, jobs.end) == (
        "app/services/x/scheduled_jobs.py",
        13,
        15,
    )
    helper = source_read.read(index, "app.services.x.scheduled_jobs.helper")
    assert helper.text is not None and helper.text.startswith("@cache\ndef helper")


def test_a_module_reads_as_its_names(index: source_index.Index) -> None:
    """No name: what it defines and where, to pick one from."""
    module = source_read.read(index, "app.services.x.scheduled_jobs")
    assert module.text is None
    assert module.names == {"_f": 5, "helper": 9, "JOBS": 13}


def test_only_the_apps_own_names_read(index: source_index.Index) -> None:
    """Not tests, not a library, not a name the module lacks."""
    for name in ("tests.test_x.SECRET", "os.path", "app.nowhere.X"):
        with pytest.raises(ValueError):
            source_read.read(index, name)
    with pytest.raises(ValueError, match="JOBS"):
        source_read.read(index, "app.services.x.scheduled_jobs.MISSING")


def test_a_long_definition_is_cut(
    index: source_index.Index, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(source_read, "MAX_LINES", 2)
    jobs = source_read.read(index, "app.services.x.scheduled_jobs.JOBS")
    assert jobs.text == 'JOBS = (\n    ServiceJob("read", _f),'
    assert jobs.cut


async def test_the_source_is_an_admins(monkeypatch: pytest.MonkeyPatch) -> None:
    """Through ``ontology``: an admin reads it, no one else, and no one
    while the source is hidden."""
    name = "app.services.system.source_read.MAX_LINES"
    with acting_as(None, "assistant", admin=True):
        read = result_data(await ontology_reads.ontology(source=name))
    assert read["text"].startswith("MAX_LINES =")
    with acting_as(None, "assistant", admin=False), pytest.raises(ValueError):
        await ontology_reads.ontology(source=name)
    monkeypatch.setattr(settings, "APP_ENV", "production")
    if hasattr(settings, "OVERSEER_CODE_ENABLED"):
        monkeypatch.setattr(settings, "OVERSEER_CODE_ENABLED", False)
    with acting_as(None, "assistant", admin=True), pytest.raises(ValueError):
        await ontology_reads.ontology(source=name)
