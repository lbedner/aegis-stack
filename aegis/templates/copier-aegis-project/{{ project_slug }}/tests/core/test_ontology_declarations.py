"""What the app declares, read from its source (``ontology.declarations``):
the same tools, jobs, Redis keys, change types and secrets the model finds
by importing the app, so a tree that is not running (the templates) is
read the same. Every stack runs it, so whatever parts it has are held to
it. What the source does not say literally is ``UNREAD``, which only
shrinks."""

from collections.abc import Iterable
from functools import cache
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.core import secrets, source_index
from app.core.constants import ComponentName
from app.core.ontology import Kind, SystemModel, system_model
from app.core.ontology.declarations import Declarations, read
from app.core.ontology.model import Node, node_id
from app.core.ontology.parts import node_of
from tests._files import write_tree

# Why the source does not say them literally.
ERRORS = "errors/store.py builds its REDIS_KEYS in a loop over its keys"
SERIES = "series_keys.py makes its families with a helper, the tiers in a loop"
KEPT_KEY = "deploy/agent.py names them with kept_key(...), a call"
MEMORY = "memory_changes.py registers its change types in a loop"
HOSTING = "deploy/agent.py makes a token per hosting provider, in a loop"
PROVIDERS = "provider_management.py makes a key per AI provider, in a loop"

# What the import path finds that the source does not say literally, by
# node id (a secret as ``secret:<name>``), with why. Only shrinks: an
# entry the source reads now fails until it is removed. One a stack does
# not have is not looked for.
UNREAD: dict[str, str] = {
    "change:memory.forget": MEMORY,
    "change:memory.replace": MEMORY,
    "change:memory.save": MEMORY,
    "change:memory.update": MEMORY,
    "keys:aegis:errors:*:all": ERRORS,
    "keys:aegis:errors:*:bytes": ERRORS,
    "keys:aegis:errors:*:cursors": ERRORS,
    "keys:aegis:errors:*:issues": ERRORS,
    "keys:aegis:errors:*:lease": ERRORS,
    "keys:aegis:errors:*:occurrences:*": ERRORS,
    "keys:aegis:errors:*:records": ERRORS,
    "keys:aegis:errors:*:search": ERRORS,
    "keys:aegis:errors:*:status": ERRORS,
    "keys:aegis:errors:*:summaries": ERRORS,
    "keys:aegis:errors:*:watermark": ERRORS,
    "keys:aegis:events:errors:*": ERRORS,
    "keys:deploy:account:*": KEPT_KEY,
    "keys:deploy:catalog:*": KEPT_KEY,
    "keys:deploy:footprint": KEPT_KEY,
    "keys:series-300:*": SERIES,
    "keys:series-60:*": SERIES,
    "keys:series-changes": SERIES,
    "keys:series-claim:*": SERIES,
    "keys:series-hour:*": SERIES,
    "keys:series-index-*:*": SERIES,
    "keys:series-latest:*": SERIES,
    "keys:series-watch:*": SERIES,
    "secret:ANTHROPIC_API_KEY": PROVIDERS,
    "secret:CLOUDFLARE_API_TOKEN": HOSTING,
    "secret:COHERE_API_KEY": PROVIDERS,
    "secret:DIGITALOCEAN_TOKEN": HOSTING,
    "secret:GOOGLE_API_KEY": PROVIDERS,
    "secret:GROQ_API_KEY": PROVIDERS,
    "secret:HCLOUD_TOKEN": HOSTING,
    "secret:LLM7_API_KEY": PROVIDERS,
    "secret:MISTRAL_API_KEY": PROVIDERS,
    "secret:OLLAMA_API_KEY": PROVIDERS,
    "secret:OPENAI_API_KEY": PROVIDERS,
    "secret:OPEN_ROUTER_API_KEY": PROVIDERS,
    "secret:POLLINATIONS_API_KEY": PROVIDERS,
}


@pytest.fixture
def found(app: FastAPI, client: TestClient) -> tuple[SystemModel, Declarations]:
    model = system_model(app)
    ids = {n.id for n in model.nodes}
    index = source_index.project()
    return model, read(index, cache(lambda module: node_of(module, index, ids)))


def _by_id(nodes: Iterable[Node]) -> dict[str, dict[str, Any]]:
    return {n.id: n.model_dump() for n in nodes}


def _imported(model: SystemModel, kind: Kind) -> dict[str, dict[str, Any]]:
    return _by_id(n for n in model.nodes if n.kind == kind)


def _secrets() -> dict[str, dict[str, Any]]:
    """The secrets the owners declare (``SECRETS``), not the settings'."""
    return {f"secret:{s.name}": _secret(s) for s in secrets.declared() if s.module}


def _secret(entry: secrets.Secret) -> dict[str, Any]:
    return {
        "owner": entry.owner,
        "label": entry.label,
        "secret": entry.secret,
        "module": entry.module,
    }


def _read(declared: Declarations) -> dict[str, dict[str, dict[str, Any]]]:
    return {
        Kind.TOOL: _by_id(declared.tools),
        Kind.JOB: _by_id(declared.jobs),
        Kind.KEYS: _by_id(declared.keys),
        Kind.CHANGE: _by_id(declared.changes),
        "secret": {f"secret:{s.name}": _secret(s) for s in declared.secrets},
    }


def _differences(model: SystemModel, declared: Declarations) -> list[str]:
    ids = {n.id for n in model.nodes}
    source = _read(declared)
    if node_id(Kind.COMPONENT, ComponentName.CACHE) not in ids:  # none kept
        source[Kind.KEYS] = {}
    found: list[str] = []
    for kind, read_ in source.items():
        imported = _secrets() if kind == "secret" else _imported(model, Kind(kind))
        for key in sorted(imported.keys() - read_.keys() - UNREAD.keys()):
            found.append(f"{key}: imported, not read from source")
        for key in sorted(read_.keys() - imported.keys()):
            found.append(f"{key}: read from source, not imported")
        for key in sorted(imported.keys() & read_.keys()):
            if imported[key] != read_[key]:
                found.append(f"{key}: {read_[key]} read, {imported[key]} imported")
        found += [
            f"{key}: in UNREAD, but the source reads it now"
            for key in sorted(UNREAD.keys() & read_.keys())
        ]
    return found


def test_the_source_declares_what_importing_finds(
    found: tuple[SystemModel, Declarations],
) -> None:
    model, declared = found
    assert _differences(model, declared) == []


def test_a_value_is_read_where_the_source_says_it(tmp_path: Path) -> None:
    """A constant followed through an import, joined, formatted, or one
    entry of a dict; a declaration built in a loop is not read."""
    write_tree(
        tmp_path,
        {
            "app/keys.py": 'PREFIX = "box:"\nTABLE = {"one": "one:*", "n": len("x")}\n',
            "app/kept.py": (
                "from app.keys import PREFIX, TABLE\n"
                'KEY = "day:{day}"\n'
                "REDIS_KEYS = (\n"
                '    KeyFamily(PREFIX + "*", "hash", "Boxes", "Each box", "B"),\n'
                '    KeyFamily(KEY.format(day="*"), "string", "Days", "Each day", "D"),\n'
                '    KeyFamily(TABLE["one"], "set", "Ones", "Each one", "O", db="X"),\n'
                ")\n"
                "SECRETS = tuple(Secret(n, owner=n) for n in ('A', 'B'))\n"
            ),
        },
    )
    declared = read(source_index.at(tmp_path), lambda module: None)
    assert [(k.name, k.db) for k in declared.keys] == [
        ("box:*", "REDIS_DB"),
        ("day:*", "REDIS_DB"),
        ("one:*", "X"),
    ]
    assert declared.secrets == []


def test_a_call_gated_on_a_missing_module_is_not_read(tmp_path: Path) -> None:
    """``if find_spec("app.x"):`` registers only where ``app.x`` is."""
    write_tree(
        tmp_path,
        {
            "app/there.py": "",
            "app/tools.py": (
                "def f() -> None: ...\n"
                'if importlib.util.find_spec("app.there"):\n'
                '    register_tool("kept", f, effect="read")\n'
                'if importlib.util.find_spec("app.gone"):\n'
                '    register_tool("dropped", f, effect="read")\n'
            ),
        },
    )
    declared = read(source_index.at(tmp_path), lambda module: None)
    assert [t.name for t in declared.tools] == ["kept"]
