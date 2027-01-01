"""Stored bytes, addressed by their own content.

The seam every backend implements (``tests/_storage.py``). Keys are derived
from the payload's digest rather than from a filename or a path, which is
what makes moving to a bucket a byte copy instead of a migration: the same
key resolves identically wherever the bytes happen to live.
"""

import asyncio
from pathlib import Path

import pytest

from app.core.storage import FilesystemStorage, content_key
from tests._storage import HELLO, keeps_what_it_is_given, refuses_a_key_it_never_gave


@pytest.fixture
def store(tmp_path: Path) -> FilesystemStorage:
    return FilesystemStorage(tmp_path)


def _files(root: Path) -> list[str]:
    return [str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()]


def test_the_key_is_the_digest_in_folders_and_nothing_else() -> None:
    """A key that remembers a filename or a path breaks on the move."""
    assert content_key(b"hello") == HELLO


async def test_it_keeps_what_it_is_given(store: FilesystemStorage) -> None:
    await keeps_what_it_is_given(store)


async def test_it_refuses_a_key_it_never_gave(store: FilesystemStorage) -> None:
    await refuses_a_key_it_never_gave(store)


def test_its_name_is_the_one_rows_were_saved_under() -> None:
    assert FilesystemStorage.backend_name == "filesystem"


async def test_it_offers_no_presigned_urls(store: FilesystemStorage) -> None:
    """Files are served through the app; only a bucket can sign a link."""
    assert await store.presigned_url(HELLO, expires_seconds=60) is None


async def test_the_same_bytes_stored_twice_are_one_object(
    store: FilesystemStorage, tmp_path: Path
) -> None:
    assert await store.put(b"hello") == await store.put(b"hello")
    assert _files(tmp_path) == [HELLO]


async def test_concurrent_writes_of_the_same_bytes_do_not_collide(
    store: FilesystemStorage, tmp_path: Path
) -> None:
    """Two callers storing the SAME payload is the common case, not a
    rare one - a shared staging path would let them interleave into a
    corrupt object."""
    payload = b"x" * 200_000

    keys = await asyncio.gather(*(store.put(payload) for _ in range(12)))

    assert set(keys) == {content_key(payload)}
    assert await store.get(keys[0]) == payload
    assert _files(tmp_path) == [keys[0]]
