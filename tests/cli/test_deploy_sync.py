"""What a deploy puts on the server, and what it takes off.

``aegis deploy`` rsynced without ``--delete``, so a file removed from the
project lived on the server forever and got baked into the image built from
that directory. It bit aegis-pulse in prod: a surviving ``llm_vendor.py``
re-registered a model the migration had just dropped, while the health check
passed and the deploy reported success (aegis-stack#1130).

These run the real rsync between two local directories: a wrong exclude
spelling would satisfy an assertion about argv and still destroy a production
Let's Encrypt store.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from aegis.commands import deploy as deploy_mod
from aegis.i18n import t
from tests._files import read_tree, write_tree
from tests._git import git


def test_the_server_gets_the_project_and_keeps_what_is_only_its_own(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source, server = tmp_path / "project", tmp_path / "server"
    write_tree(source, {"app/kept.py": "new", "traefik/traefik.yml": "new"})
    write_tree(
        server,
        {
            "app/kept.py": "stale",
            # Removed from the project three versions ago; still importable.
            "app/llm_vendor.py": "stale",
            "traefik/traefik.yml": "stale",
            # Lost, it is issued again, and Let's Encrypt limits how often.
            "traefik/acme/acme.json": "certificates",
            ".env": "production",
            # A credential an operator put there, mounted into the app (#2124).
            "secrets/key.json": "credential",
            # ``server.keep`` names this one.
            "uploads/a.png": "picture",
        },
    )

    assert deploy_mod._sync_tree(source, f"{server}/", keep=["uploads/"]) == 0

    assert read_tree(server) == {
        "app/kept.py": "new",
        "traefik/traefik.yml": "new",
        "traefik/acme/acme.json": "certificates",
        ".env": "production",
        "secrets/key.json": "credential",
        "uploads/a.png": "picture",
    }
    out = capsys.readouterr().out
    summary = out.split(t("deploy.sync_deleted", count=1))[-1]
    assert summary != out
    assert "app/llm_vendor.py" in summary


def test_a_deleted_path_is_read_from_either_rsyncs_words() -> None:
    """GNU's; the test above reads this machine's."""
    assert deploy_mod._deleted_paths(
        "*deleting app/llm_vendor.py\n>f+++++++ app/kept.py\n"
    ) == ["app/llm_vendor.py"]


@pytest.mark.parametrize(
    ("server", "keep"),
    [({"keep": ["uploads/", "certs/x.pem"]}, ["uploads/", "certs/x.pem"]), ({}, [])],
)
def test_what_the_server_keeps_is_named_in_its_config(
    server: dict[str, list[str]], keep: list[str]
) -> None:
    assert deploy_mod._server_keep({"server": {"host": "h", **server}}) == keep


class TestTrackedTree:
    """A deploy ships what git tracks, not whatever sits in the directory.

    The rsync excludes named ``.env`` exactly, so ``.env.backup-*`` (a copy
    of the production secrets), scratch notes and local dumps all went to
    the server (aegis-stack#1557).
    """

    def _project(self, tmp_path: Path) -> Path:
        source = tmp_path / "project"
        write_tree(source, {"app/kept.py": "kept", "app/gone.py": "gone"})
        git(source, "init", "-q")
        git(source, "add", "app")
        (source / "app" / "gone.py").unlink()  # deleted, not yet committed
        write_tree(source, {".env.backup-20260911": "SECRET", "notes.md": "scratch"})
        return source

    def test_only_tracked_files_reach_the_server(self, tmp_path: Path) -> None:
        source = self._project(tmp_path)
        # The backup leaked with an earlier deploy: the next takes it back off.
        server = tmp_path / "server"
        write_tree(server, {".env.backup-20260101": "SECRET", ".env": "production"})

        with deploy_mod._tracked_tree(source) as shipped:
            assert deploy_mod._sync_tree(shipped, f"{server}/", keep=[]) == 0

        assert read_tree(server) == {".env": "production", "app/kept.py": "kept"}

    def test_a_tree_outside_git_ships_as_it_is(self, tmp_path: Path) -> None:
        (tmp_path / "app.py").write_text("x\n")
        with deploy_mod._tracked_tree(tmp_path) as shipped:
            assert shipped == tmp_path

    def test_a_repo_tracking_nothing_ships_the_tree(self, tmp_path: Path) -> None:
        """An empty shipped tree would ``--delete`` the server's code."""
        (tmp_path / "app.py").write_text("x\n")
        git(tmp_path, "init", "-q")
        with deploy_mod._tracked_tree(tmp_path) as shipped:
            assert shipped == tmp_path
