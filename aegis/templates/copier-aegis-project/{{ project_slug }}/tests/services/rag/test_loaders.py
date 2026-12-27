"""Tests for RAG document loaders."""

from pathlib import Path

import pytest

from app.services.rag.loaders import (
    CodebaseLoader,
    excluded,
    get_extension_info,
    get_supported_extensions,
)


@pytest.fixture
def sample_codebase(tmp_path: Path) -> Path:
    """Create a sample codebase for testing."""
    # Create Python files
    (tmp_path / "main.py").write_text("def main():\n    print('hello')")
    (tmp_path / "utils.py").write_text("def helper(): pass")

    # Create subdirectory with files
    lib_dir = tmp_path / "lib"
    lib_dir.mkdir()
    (lib_dir / "core.py").write_text("class Core: pass")

    # Create non-code files
    (tmp_path / "README.md").write_text("# Project")
    (tmp_path / "config.yaml").write_text("key: value")

    # Create files to exclude
    pycache = tmp_path / "__pycache__"
    pycache.mkdir()
    (pycache / "main.cpython-311.pyc").write_bytes(b"compiled")

    return tmp_path


async def test_a_file_is_loaded_with_what_it_is(tmp_path: Path) -> None:
    path = tmp_path / "example.py"
    path.write_text("# Example code\nx = 1")

    (doc,) = await CodebaseLoader().load(path)

    assert doc.content == "# Example code\nx = 1"
    said = {
        "source": str(path.absolute()),
        "file_name": "example.py",
        "extension": ".py",
        "file_type": "code",
        "language": "python",
        "size_bytes": 20,
    }
    assert said.items() <= doc.metadata.items()


@pytest.mark.parametrize(
    ("extensions", "names"),
    [
        (None, ["README.md", "config.yaml", "core.py", "main.py", "utils.py"]),
        ([".py"], ["core.py", "main.py", "utils.py"]),
    ],
)
async def test_a_folder_is_loaded_whole_or_by_type(
    sample_codebase: Path, extensions: list[str] | None, names: list[str]
) -> None:
    """Never what is made from its files (``__pycache__``)."""
    docs = await CodebaseLoader().load(sample_codebase, extensions=extensions)

    assert sorted(doc.metadata["file_name"] for doc in docs) == names


async def test_a_path_with_nothing_there_is_said_to_be_missing() -> None:
    with pytest.raises(FileNotFoundError):
        await CodebaseLoader().load("/nonexistent/path")


def test_the_types_it_reads_are_known_by_their_extension() -> None:
    common = {".py", ".js", ".ts", ".md", ".json", ".yaml"}

    assert common <= set(get_supported_extensions())
    assert get_extension_info(".PY") == {"type": "code", "language": "python"}
    assert get_extension_info(".unknown") is None


def test_the_files_a_load_reads_are_named_first(sample_codebase: Path) -> None:
    """What indexing streams in batches: a folder's files, as ``load`` would
    read them (its types, nothing excluded), a file itself, before any is
    read; FileNotFoundError for nothing there."""
    loader = CodebaseLoader()

    found = loader.files(sample_codebase, [".py"])

    assert sorted(p.name for p in found) == ["core.py", "main.py", "utils.py"]
    readme = sample_codebase / "README.md"
    assert loader.files(readme) == [readme]
    with pytest.raises(FileNotFoundError):
        loader.files(sample_codebase / "gone")


async def test_an_empty_file_loads_as_nothing_a_wrong_one_fails(tmp_path: Path) -> None:
    """Empty (an ``__init__.py``): nothing to know, not a failure. A type
    it does not read, or a file it cannot, says so: a caller tells them
    apart from an empty one."""
    loader = CodebaseLoader()
    (tmp_path / "__init__.py").write_text("\n")
    (tmp_path / "blob.bin").write_bytes(b"\0")

    assert await loader.load(tmp_path / "__init__.py") == []
    with pytest.raises(ValueError, match="blob.bin"):
        await loader.load(tmp_path / "blob.bin")
    assert await loader.load(tmp_path) == []  # a folder skips both quietly


def test_a_deploy_backup_is_not_source() -> None:
    """Each one is a whole copy of the app, on the server it runs on."""
    assert excluded(Path("backups/2026-11-01_020000/files/app/main.py"))
