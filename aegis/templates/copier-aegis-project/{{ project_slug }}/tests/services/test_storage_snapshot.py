"""The nightly storage backup leaves out ``CACHE_DIR``: files the app can
download again (the network owner file) need no copy."""

from pathlib import Path
import tarfile

import pytest

from app.core.storage import CACHE_DIR

backup = pytest.importorskip("app.services.system.backup")
if not hasattr(backup, "_snapshot_storage"):
    pytest.skip("no backups without a database and a scheduler", allow_module_level=True)


def test_the_snapshot_skips_files_the_app_can_download_again(tmp_path: Path) -> None:
    root = tmp_path / "storage"
    (root / "sha256").mkdir(parents=True)
    (root / "sha256" / "doc").write_bytes(b"kept")
    (root / CACHE_DIR / "network-owner").mkdir(parents=True)
    (root / CACHE_DIR / "network-owner" / "GeoLite2-ASN.mmdb").write_bytes(b"left")

    backup._snapshot_storage(root, tmp_path / "out.tar")

    with tarfile.open(tmp_path / "out.tar") as tar:
        names = tar.getnames()
    assert "storage/sha256/doc" in names
    assert not any(CACHE_DIR in name for name in names)
