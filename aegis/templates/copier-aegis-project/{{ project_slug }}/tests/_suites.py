"""A project's own tests to read, one weak and one sound, standing in for
this app's (``testing_patterns``)."""

from pathlib import Path

import pytest

from app.services.system import testing_patterns
from tests._files import write_tree

# Auth's, by its import; weak on line 3, whichever way the call goes.
WEAK = (
    "import app.services.auth.service\n"
    "def test_up(client):\n"
    "    assert client.get('/').status_code in [200, 503]\n"
)
# The base a creating route's tests come from, cut to one test.
CREATES = "class Creates:\n    def test_reads_back(self): ...\n"
SOUND = "def test_it():\n    assert made() == 3\n"


def serve(monkeypatch: pytest.MonkeyPatch, root: Path, files: dict[str, str]) -> None:
    """The project's tests are ``root``'s ``files``, and no others."""
    monkeypatch.setattr(testing_patterns, "PROJECT_ROOT", root)
    write_tree(root, files)
