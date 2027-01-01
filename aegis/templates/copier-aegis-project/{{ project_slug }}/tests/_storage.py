"""What every object store must do, checked on each backend
(``test_storage``, ``components/test_storage_s3``): a caller picks neither,
so the two may not answer differently."""

import pytest

from app.core.storage import ObjectStorage

# The digest of ``hello``, written out: rows keep the key, so one computed
# another way would orphan every object already stored.
HELLO = "sha256/2c/f2/2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824"


async def keeps_what_it_is_given(store: ObjectStorage) -> None:
    """Absence is an answer, never an error, before the bytes and after."""
    assert await store.get(HELLO) is None
    assert await store.exists(HELLO) is False
    assert await store.delete(HELLO) is False

    assert await store.put(b"hello", content_type="text/plain") == HELLO
    assert await store.get(HELLO) == b"hello"
    assert await store.exists(HELLO) is True

    assert await store.delete(HELLO) is True
    assert await store.exists(HELLO) is False
    assert await store.delete(HELLO) is False


async def refuses_a_key_it_never_gave(store: ObjectStorage) -> None:
    """Keys arrive from a database column; a traversal in one must not
    reach what the store was never given."""
    for ask in (store.get, store.exists, store.delete, store.presigned_url):
        with pytest.raises(ValueError, match="key"):
            await ask("../../etc/passwd")
