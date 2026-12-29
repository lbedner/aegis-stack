"""Every metadata key the dashboard reads is produced by something.

``ComponentStatus.metadata`` is ``dict[str, Any]``, and the dashboard
reads it exclusively through ``.get(key, default)``. That means a key
nobody produces does not raise, does not log, and does not fail a test:
it renders as ``0``, ``-`` or blank, which looks like a real reading.

A backend modal advertising "CPU Usage (0 cores)" on every machine is
what that looks like in practice - it read ``core_count`` while the
health check published ``cpu_count``, and the default made the mismatch
invisible for as long as nobody counted their own cores.

The producer and the consumer live in different files with only a string
between them, so this is the contract. It is a repo test rather than a
generated-project one because any single stack renders only a subset of
both sides.
"""

import ast
import re
from pathlib import Path

from tests.core._templates import APP, modules

FRONTENDS = (APP / "components/frontend", APP / "components/web_frontend")
READ = re.compile(r"metadata\.get\(\s*[\"']([a-zA-Z_0-9]+)[\"']")


def _reads(path: Path) -> bool:
    """A page, or what a page is made of (``services/system/ui_*.py``)."""
    in_a_page = any(frontend in path.parents for frontend in FRONTENDS)
    return in_a_page or path.match("services/system/ui*")


def _read() -> dict[str, set[str]]:
    """Each metadata key a page reads, and where."""
    found: dict[str, set[str]] = {}
    for path in APP.rglob("*"):
        if path.suffix in (".py", ".jinja", ".html") and _reads(path):
            for key in READ.findall(path.read_text()):
                found.setdefault(key, set()).add(path.name)
    return found


def _written(tree: ast.Module) -> set[str | None]:
    """The names a module gives a value under: a dict's keys, a call's
    keywords, ``d["key"] = value``, a model's fields. Not a variable's."""
    keys: set[str | None] = set()
    named: list[ast.expr | None] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            named += node.keys
        elif isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store):
            named.append(node.slice)
        elif isinstance(node, ast.keyword):
            keys.add(node.arg)
        elif isinstance(node, ast.ClassDef):
            keys |= {
                ast.unparse(each.target)
                for each in node.body
                if isinstance(each, ast.AnnAssign)
            }
    return keys | {str(key.value) for key in named if isinstance(key, ast.Constant)}


def test_every_key_a_page_reads_is_written_by_something() -> None:
    read = _read()
    assert len(read) > 100, "the reads are no longer found"
    written = set().union(*(_written(t) for p, t in modules() if not _reads(p)))
    assert {key: where for key, where in read.items() if key not in written} == {}
