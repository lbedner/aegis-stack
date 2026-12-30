"""The S3 backend speaks the same protocol as the filesystem one.

moto stands in for the bucket, so the suite needs no server. The
property under test is the seam itself: same key in, same bytes out,
absence as an answer, and the bucket created on first use rather than
by hand.
"""

from collections.abc import Iterator
from typing import Any

from moto import mock_aws
import pytest

from app.components.storage import s3
from app.components.storage.s3 import S3Storage
from app.core.storage import content_key


def _s3(**where: str) -> S3Storage:
    keys = {"access_key": "testing", "secret_key": "testing"}
    return S3Storage(
        bucket="unit-test-bucket",
        **{"endpoint_url": None, **keys, **where},
        region="us-east-1",
        path_style=True,
    )


@pytest.fixture
def aws(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    with mock_aws():
        yield


@pytest.fixture
def store(aws: None) -> S3Storage:
    """One nothing has been put in: its bucket does not exist yet."""
    return _s3()


@pytest.fixture
def bucket(store: S3Storage) -> S3Storage:
    """One whose bucket is there."""
    store._ensure_bucket()
    return store


class _FakeClientError(Exception):
    def __init__(self, code: str) -> None:
        self.response = {"Error": {"Code": code}}


class _StubClient:
    """Just enough of the boto3 client to ask what is there."""

    def __init__(self, head_error: str | None) -> None:
        self._head_error = head_error
        self.created: list[dict] = []
        self.deleted: list[str] = []
        self.exceptions = type("E", (), {"ClientError": _FakeClientError})

    def head_bucket(self, **kwargs: str) -> None:
        if self._head_error:
            raise _FakeClientError(self._head_error)

    head_object = head_bucket

    def create_bucket(self, **kwargs) -> None:
        self.created.append(kwargs)

    def delete_object(self, **kwargs: str) -> None:
        self.deleted.append(kwargs["Key"])


def _answering(
    head_error: str | None, *, endpoint: str | None = None, region: str = "us-east-1"
) -> S3Storage:
    """A store whose client answers every ``head`` with ``head_error``."""
    store = S3Storage.__new__(S3Storage)
    store.bucket, store.endpoint_url, store.region = "b", endpoint, region
    store._client, store._bucket_ready = _StubClient(head_error), False
    return store


class TestARefusalIsNotAbsence:
    """A delete told there is nothing there leaves bytes no row names."""

    async def test_a_refused_request_raises(self) -> None:
        store = _answering("403")
        with pytest.raises(_FakeClientError):
            await store.exists(content_key(b"x"))
        with pytest.raises(_FakeClientError):
            await store.delete(content_key(b"x"))

    async def test_a_missing_object_is_an_answer(self) -> None:
        store = _answering("404")
        assert not await store.exists(content_key(b"x"))
        assert not await store.delete(content_key(b"x"))
        assert store._client.deleted == []

    async def test_what_is_there_is_deleted(self) -> None:
        store = _answering(None)
        assert await store.delete(content_key(b"x"))
        assert store._client.deleted == [content_key(b"x")]


class TestEnsureBucket:
    def test_a_missing_bucket_is_created(self) -> None:
        store = _answering("404", endpoint="http://seaweedfs:8333")
        store._ensure_bucket()
        assert store._client.created == [{"Bucket": "b"}]

    def test_aws_outside_us_east_1_names_the_region(self) -> None:
        store = _answering("NoSuchBucket", region="eu-west-1")
        store._ensure_bucket()
        assert store._client.created == [
            {
                "Bucket": "b",
                "CreateBucketConfiguration": {"LocationConstraint": "eu-west-1"},
            }
        ]

    def test_any_other_error_is_not_a_reason_to_create(self) -> None:
        store = _answering("AccessDenied")
        with pytest.raises(_FakeClientError):
            store._ensure_bucket()
        assert store._client.created == []


class TestS3Storage:
    async def test_put_then_get_round_trips_under_the_content_key(
        self, store: S3Storage
    ) -> None:
        key = await store.put(b"renewal request", content_type="text/plain")

        assert key == content_key(b"renewal request")
        assert await store.get(key) == b"renewal request"
        assert store.backend_name == "s3"

    async def test_absence_is_an_answer(self, store: S3Storage) -> None:
        missing = content_key(b"never stored")

        assert await store.get(missing) is None
        assert await store.exists(missing) is False
        assert await store.delete(missing) is False

    async def test_delete_removes_and_reports(self, store: S3Storage) -> None:
        key = await store.put(b"short lived")

        assert await store.delete(key) is True
        assert await store.exists(key) is False

    async def test_an_empty_store_is_reachable_and_gets_its_bucket(
        self, store: S3Storage
    ) -> None:
        """Before the first upload there is no bucket; that is not an outage."""
        assert await store.reachable() is True
        # The bucket itself now answers a HEAD; an object in it still does not.
        store._client.head_bucket(Bucket=store.bucket)
        assert await store.exists(content_key(b"anything")) is False

    async def test_a_presigned_url_names_the_key(self, store: S3Storage) -> None:
        key = await store.put(b"shareable")

        url = await store.presigned_url(key, expires_seconds=60)

        assert url is not None and key in url and "X-Amz-Signature" in url

    async def test_a_bad_key_is_refused_before_any_request(
        self, store: S3Storage
    ) -> None:
        with pytest.raises(ValueError):
            await store.get("../../etc/passwd")


class TestListing:
    """The Overseer's Storage page reads the bucket, capped like Redis."""

    async def test_every_object_comes_with_its_size_and_time(
        self, store: S3Storage
    ) -> None:
        for data in (b"a", b"bb", b"ccc"):
            await store.put(data)
        some, truncated = await store.list_objects(limit=2)
        assert len(some) == 2 and truncated is True
        objects, truncated = await store.list_objects(limit=10)
        assert truncated is False
        assert sorted(o["size"] for o in objects) == [1, 2, 3]
        assert {o["key"] for o in objects} == {
            content_key(d) for d in (b"a", b"bb", b"ccc")
        }
        assert all(o["modified"] is not None for o in objects)

    async def test_an_empty_bucket_lists_nothing(self, store: S3Storage) -> None:
        assert await store.list_objects(limit=10) == ([], False)


class TestBrowsing:
    """Buckets, then one level of a bucket: its folders and its files.

    S3 has no folders; listing with a ``/`` delimiter returns the common
    prefixes every console draws as folders."""

    @pytest.fixture
    def seeded(self, bucket: S3Storage) -> S3Storage:
        for key in (
            "invoices/2026-09/a.pdf",
            "invoices/2026-09/b.pdf",
            "invoices/x.pdf",
            "README.md",
        ):
            bucket._client.put_object(Bucket=bucket.bucket, Key=key, Body=b"x" * 10)
        return bucket

    async def test_buckets_are_listed_by_name(self, bucket: S3Storage) -> None:
        assert [b["name"] for b in await bucket.buckets()] == ["unit-test-bucket"]

    @pytest.mark.parametrize(
        ("at", "folders", "files"),
        [
            ("", ["invoices/"], ["README.md"]),
            ("invoices/", ["invoices/2026-09/"], ["invoices/x.pdf"]),
        ],
        ids=["the top", "a folder"],
    )
    async def test_a_level_shows_its_folders_and_its_files(
        self, seeded: S3Storage, at: str, folders: list[str], files: list[str]
    ) -> None:
        level = await seeded.browse(seeded.bucket, at)
        assert level["folders"] == folders
        assert [f["key"] for f in level["files"]] == files
        assert level["truncated"] is False

        level = await seeded.browse(seeded.bucket, at, limit=1)
        assert len(level["folders"]) + len(level["files"]) == 1
        assert level["truncated"] is True


class TestFiles:
    """Download, upload and delete by bucket and key, for the Overseer's
    browser. Unlike ``put``, the caller names the key."""

    async def test_an_upload_reads_back_with_its_type(self, bucket: S3Storage) -> None:
        await bucket.upload(bucket.bucket, "docs/a.txt", b"hello", "text/plain")
        found = await bucket.fetch(bucket.bucket, "docs/a.txt")
        assert found == (b"hello", "text/plain")

    async def test_remove_deletes_and_reports(self, bucket: S3Storage) -> None:
        await bucket.upload(bucket.bucket, "a.txt", b"x", None)
        assert await bucket.remove(bucket.bucket, "a.txt") is True
        assert await bucket.fetch(bucket.bucket, "a.txt") is None
        assert await bucket.remove(bucket.bucket, "a.txt") is False

    async def test_remove_many_deletes_the_keys_it_names(
        self, bucket: S3Storage
    ) -> None:
        for key in ("a.txt", "b.txt", "c.txt"):
            await bucket.upload(bucket.bucket, key, b"x", None)
        await bucket.remove_many(bucket.bucket, ["a.txt", "b.txt"])
        left, _ = await bucket.list_objects(limit=10)
        assert [o["key"] for o in left] == ["c.txt"]


async def test_a_large_object_goes_up_in_parts(
    store: S3Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One request carrying a whole large body is what takes a small
    store down (a 486 MB export restarted the dev SeaweedFS, capped at
    512 MB). Past the part size, the bytes go up as parts, and the
    object still reads back whole under its content key."""
    part = 5 * 1024 * 1024  # S3's smallest allowed part
    monkeypatch.setattr(s3, "PART_BYTES", part)
    bodies: list[int] = []
    put_object = store._client.put_object

    def counted(**kwargs: Any) -> Any:
        bodies.append(len(kwargs["Body"]))
        return put_object(**kwargs)

    monkeypatch.setattr(store._client, "put_object", counted)
    data = bytes(range(256)) * (11 * 4096)  # 11 MiB, three parts

    key = await store.put(data, content_type="application/zip")

    assert await store.get(key) == data
    assert all(size < part for size in bodies), "a whole body went up at once"


async def test_a_presigned_link_names_the_address_a_browser_can_reach(
    aws: None,
) -> None:
    """The bucket is reached by the containers, the link by a person.

    In the dev stack the app talks to ``http://seaweedfs:8333`` and the link
    is signed *for that host* (SigV4 signs it), so a browser on the host gets
    a 403 or no answer at all. ``S3_PUBLIC_ENDPOINT_URL`` is what the link is
    signed for instead; unset, links keep naming the app's own endpoint.
    """
    store = _s3(
        endpoint_url="http://seaweedfs:8333",
        public_endpoint_url="http://localhost:8336",
    )

    url = await store.presigned_url("sha256/aa/bb/" + "0" * 64)

    assert url is not None
    assert url.startswith("http://localhost:8336/")
