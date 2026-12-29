"""A tree of files for a test, written and read: a project, or part of one."""

from pathlib import Path


def write_tree(root: Path, files: dict[str, str]) -> None:
    """Each of ``files`` (its path from ``root``: its text) written, its
    folders made. A path that ends in ``/`` is a folder with nothing in it."""
    root.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        path = root / name
        if name.endswith("/"):
            path.mkdir(parents=True, exist_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)


def read_tree(root: Path, pattern: str = "*") -> dict[str, str]:
    """What ``write_tree`` would write: each file under ``root``, and its text."""
    return {
        str(path.relative_to(root)): path.read_text()
        for path in root.rglob(pattern)
        if path.is_file()
    }
