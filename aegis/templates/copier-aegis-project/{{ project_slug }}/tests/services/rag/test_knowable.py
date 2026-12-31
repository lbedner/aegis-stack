"""What of this app a knowledge base can know (``rag.knowable``), over this
project: each part with its files the loader reads, by extension and how
big, the file types found grouped by what they are, and the files a pick
of parts and types reads (any kind of file a part owns, never its tests
or another part's)."""

import pytest

from app.core import source_index
from app.core.ontology.model import Category, Kind, PartNode
from app.services.rag import knowable
from tests._ontology import model_of

AI = PartNode(kind=Kind.SERVICE, name="ai", category=Category.APP)
RAG = PartNode(kind=Kind.SERVICE, name="ai.rag", category=Category.APP, owner=AI.id)
BACKEND = PartNode(kind=Kind.COMPONENT, name="backend", category=Category.COMPUTE)


@pytest.fixture(autouse=True)
def twin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(knowable, "current", lambda: model_of([AI, RAG, BACKEND], []))


def test_each_part_says_what_it_holds_by_file_type() -> None:
    found = knowable.knowable()

    group, picks = found.parts[0]
    assert (group, [pick for pick, *_ in picks]) == ("Services", [AI.id])
    files, size = found.held[AI.id][".py"]
    assert files > 1 and size > files
    assert ".py" in dict(found.types)["Code"]
    assert ".py" in found.ticked


def test_a_pick_reads_its_parts_files_of_the_types_ticked() -> None:
    code = set(knowable.paths_of([AI.id], [".py"]))
    others = set(knowable.paths_of([BACKEND.id], [".py"]))

    app = str(source_index.ROOT / "app")
    assert f"{app}/services/rag/knowable.py" in code
    assert f"{app}/components/backend/main.py" in others
    assert not code & others
    assert all(p.startswith(app) and p.endswith(".py") for p in code)
    assert knowable.paths_of([AI.id], [".nothing"]) == []


def test_the_docs_are_a_pick_of_their_own() -> None:
    docs = knowable.paths_of([knowable.DOCS], [".md"])

    assert docs
    assert all(p.startswith(str(source_index.ROOT / "docs")) for p in docs)


def test_what_is_left_out_is_never_read() -> None:
    """``exclude`` globs, in place of the loader's own, as a folder's are."""
    rest = knowable.paths_of([AI.id], [".py"], ["**/rag/**"])

    assert rest and not [p for p in rest if "/rag/" in p]
