"""The nightly storage backup leaves out ``CACHE_DIR``, files the app
downloads again on its own, and a store holding only those has nothing to
keep."""

from pathlib import Path
import tarfile

import pytest

from app.components.backend.security import network_owner
from app.core.config import settings

backup = pytest.importorskip("app.services.system.backup")
if not hasattr(backup, "_snapshot_storage"):
    pytest.skip("no backups without a database and a scheduler", allow_module_level=True)


@pytest.fixture
def root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    store = tmp_path / "storage"
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(store))
    network_owner.path().parent.mkdir(parents=True)
    network_owner.path().write_bytes(b"downloaded")
    return store


def test_only_downloaded_files_is_nothing_to_keep(root: Path) -> None:
    assert backup._holds_documents(root) is False


def test_the_snapshot_skips_the_downloaded_files(root: Path, tmp_path: Path) -> None:
    (root / "sha256").mkdir()
    (root / "sha256" / "doc").write_bytes(b"kept")
    assert backup._holds_documents(root) is True

    backup._snapshot_storage(root, tmp_path / "out.tar")

    with tarfile.open(tmp_path / "out.tar") as tar:
        names = tar.getnames()
    assert f"{backup.STORAGE_ARCNAME}/sha256/doc" in names
    assert not any("network-owner" in name for name in names)
