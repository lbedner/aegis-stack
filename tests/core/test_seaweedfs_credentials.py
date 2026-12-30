"""The dev object store answers only to the app's own credentials.

With no identity configured SeaweedFS treats every request as anonymous:
any key is accepted, and ListBuckets returns nothing, because an
anonymous caller owns no buckets. Handing it the app's ``S3_ACCESS_KEY``
and ``S3_SECRET_KEY`` as its admin identity closes the store to other
keys and lets the Overseer list every bucket. With auth on, ``/`` answers
403, so the healthcheck probes ``/healthz``.
"""

from tests.core._compose import compose


def test_seaweedfs_takes_the_apps_credentials_as_its_identity() -> None:
    services = compose(include_storage=True)["services"]
    app, store = (
        dict(
            entry.split("=", 1)
            for entry in services[name]["environment"]
            if "=" in entry
        )
        for name in ("webserver", "seaweedfs")
    )
    assert store["AWS_ACCESS_KEY_ID"] == app["S3_ACCESS_KEY"]
    assert store["AWS_SECRET_ACCESS_KEY"] == app["S3_SECRET_KEY"]
    assert "S3_ACCESS_KEY" in store["AWS_ACCESS_KEY_ID"]
    assert "/healthz" in " ".join(services["seaweedfs"]["healthcheck"]["test"])
