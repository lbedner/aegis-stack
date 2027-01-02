"""``rag remove`` finds files added by relative path after trying exact text."""

from pathlib import Path

import pytest

from app.cli.rag import documents as documents_cmd
from app.services.rag.models import FileIndexResult
from tests._cli import printed


class _FakeRAGService:
    def __init__(self, sources: dict[str, int] | None = None) -> None:
        self.sources: dict[str, int] = dict(sources or {})
        self.remove_calls: list[str] = []

    async def add_file(self, path: Path, collection_name: str) -> FileIndexResult:
        stored = str(path.absolute())
        self.sources[stored] = 2
        return FileIndexResult(
            file_path=stored,
            file_hash="abc123",
            chunk_ids=["c1", "c2"],
            chunk_count=2,
            action="added",
        )

    async def remove_file(
        self, source_path: str, collection_name: str
    ) -> FileIndexResult:
        self.remove_calls.append(source_path)
        removed = self.sources.pop(source_path, 0)
        return FileIndexResult(
            file_path=source_path,
            file_hash="abc123",
            chunk_ids=[],
            chunk_count=removed,
            action="removed",
        )


def _stub_service(
    monkeypatch: pytest.MonkeyPatch, sources: dict[str, int] | None = None
) -> _FakeRAGService:
    service = _FakeRAGService(sources)

    async def ready() -> None:
        return None

    monkeypatch.setattr(documents_cmd, "ensure_ready", ready)
    monkeypatch.setattr(documents_cmd, "get_rag_service", lambda: service)
    return service


def test_add_and_remove_by_relative_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    target = tmp_path / "src" / "b.py"
    target.parent.mkdir()
    target.write_text("x = 1\n")
    monkeypatch.chdir(tmp_path)
    service = _stub_service(monkeypatch)

    printed("rag", "add", "src/b.py", "-c", "code")
    assert str(Path("src/b.py").absolute()) in service.sources

    out = printed("rag", "remove", "src/b.py", "-c", "code", "--force")

    assert service.sources == {}
    assert service.remove_calls == ["src/b.py", str(Path("src/b.py").absolute())]
    assert "Removed 2" in out
    assert "src/b.py" in out


def test_remove_by_absolute_path_calls_once(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    target = tmp_path / "src" / "b.py"
    target.parent.mkdir()
    target.write_text("x = 1\n")
    abs_path = str(target.absolute())
    service = _stub_service(monkeypatch, {abs_path: 2})

    out = printed("rag", "remove", abs_path, "-c", "code", "--force")

    assert service.sources == {}
    assert service.remove_calls == [abs_path]
    assert "Removed 2" in out


def test_remove_prefers_exact_non_absolute_source(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    service = _stub_service(monkeypatch, {"src/b.py": 1})

    out = printed("rag", "remove", "src/b.py", "-c", "code", "--force")

    assert service.sources == {}
    assert service.remove_calls == ["src/b.py"]
    assert "Removed 1" in out


def test_remove_dotdot_relative_path_falls_back_to_resolved(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "sub").mkdir()
    target = tmp_path / "src" / "b.py"
    target.parent.mkdir()
    target.write_text("x = 1\n")
    resolved = str(target.resolve())
    monkeypatch.chdir(tmp_path)
    service = _stub_service(monkeypatch, {resolved: 3})

    out = printed("rag", "remove", "sub/../src/b.py", "-c", "code", "--force")

    assert service.sources == {}
    assert service.remove_calls[-1] == resolved
    assert "Removed 3" in out


def test_remove_missing_file_reports_no_chunks_and_exits_zero(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    _stub_service(monkeypatch)

    out = printed("rag", "remove", "missing.py", "-c", "code", "--force")

    assert "No chunks found" in out
    assert "missing.py" in out
