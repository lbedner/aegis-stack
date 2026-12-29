"""Every container built from the app image sees the same folders.

A service's own ``volumes:`` or ``environment:`` list REPLACES the ``x-app``
anchor's (YAML merge keys never join lists), and several services declare
one. The scheduler lost the object store that way and every scheduled job
ran against a private, empty one (#1251); the worker wrote its database
backups into its own layer, gone with the next deploy (#1560); and a SQLite
file nothing mounted started empty after each. So a folder is a mount on
each of them, and its path is the image's own ``ENV``.
"""

from typing import Any

import pytest

from tests.core._compose import app_services, compose, render

STORAGE = "storage-data:/data/storage"
SQLITE = "./data:/code/data"
BACKUPS = "backup-data:/var/backups/app"
FULL = {
    f"include_{part}": True
    for part in ("worker", "scheduler", "redis", "database", "storage", "ingress")
} | {"include_observability": True, "database_engine": "sqlite"}


def _compose(**answers: Any) -> dict[str, Any]:
    return compose(**FULL | answers)


@pytest.mark.parametrize(
    ("answers", "shared"),
    [
        ({}, {STORAGE, SQLITE, BACKUPS}),
        ({"scheduler_backend": "sqlite"}, {STORAGE, SQLITE, BACKUPS}),
        # Its data is in a container of its own.
        ({"database_engine": "postgres"}, {STORAGE, BACKUPS}),
        # No scheduler to ask for a backup.
        ({"include_scheduler": False}, {STORAGE, SQLITE}),
        ({"include_database": False}, {STORAGE}),
    ],
)
def test_every_app_container_mounts_the_same_folders(
    answers: dict[str, Any], shared: set[str]
) -> None:
    stack = _compose(**answers)
    services = app_services(stack)
    assert {"webserver", "worker-system"} <= services.keys()
    mounts = {name: set(service["volumes"]) for name, service in services.items()}
    assert mounts == dict.fromkeys(services, shared)

    # Compose refuses to start on a named volume nobody declared.
    named = {
        str(mount).split(":")[0]
        for service in stack["services"].values()
        for mount in service.get("volumes", [])
    }
    assert {name for name in named if name[0] not in "./"} <= set(stack["volumes"])


@pytest.mark.parametrize(
    ("setting", "path", "without"),
    [
        ("STORAGE_ROOT", STORAGE.split(":")[1], None),
        ("DATABASE_BACKUP_DIR", BACKUPS.split(":")[1], "include_scheduler"),
    ],
)
def test_the_image_says_where_each_folder_is(
    setting: str, path: str, without: str | None
) -> None:
    assert f"ENV {setting}={path}\n" in render("Dockerfile.jinja", **FULL)
    if without:
        assert setting not in render("Dockerfile.jinja", **FULL | {without: False})

    # A compose list would carry it to that service alone.
    for name, service in _compose()["services"].items():
        keys = [str(entry).split("=")[0] for entry in service.get("environment", [])]
        assert setting not in keys, name
