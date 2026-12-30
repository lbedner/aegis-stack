"""The app's half of the deploy agent's queue (``aegis deploy-agent``): what
it asks for, refuses to ask for, and reads back."""

import json
from typing import Any

import pytest

from app.components.deploy import agent
from app.components.deploy.protocol import RefusedError, kept_key
from app.core import secrets
from app.core.config import settings
from app.services.system import hosting, redis_facts, redis_keys
from app.services.system.job_store import RedisJobStore
from tests._fake_redis import FakeRedis
from tests._probe import answering
from tests._secret_settings import FakeStore, use_store

BACKUP = {"backup": "2026-10-01_020000"}
CATALOG = {"provider": "digitalocean"}
TOKEN = "dop_v1_from-the-app-wxyz"


@pytest.fixture
def redis(monkeypatch: pytest.MonkeyPatch) -> FakeRedis:
    """The stack's Redis, faked: there in any stack, with or without one."""
    fake = FakeRedis()
    monkeypatch.setattr(agent, "has_redis", lambda: True)
    monkeypatch.setattr(agent, "_client", lambda: fake)
    return fake


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> FakeStore:
    """No provider token in ``.env``, and a secrets store to set one in."""
    for p in hosting.PROVISIONABLE:
        monkeypatch.setitem(settings.__dict__, p.token, None)
    monkeypatch.setattr(hosting, "deploy_config", lambda *_: {})
    return use_store(monkeypatch)


def _sent(redis: FakeRedis) -> dict[str, Any]:
    (raw,) = redis.lists[agent.REQUESTS]
    return json.loads(raw)


async def test_a_request_is_queued_with_its_job_waiting(redis: FakeRedis) -> None:
    job_id = await agent.enqueue("rollback", BACKUP | {"unused": ""}, "ada")
    request = _sent(redis)
    assert (request["job_id"], request["action"], request["by"]) == (
        job_id,
        "rollback",
        "ada",
    )
    assert request["args"] == BACKUP and request["at"]
    job = await agent.job()
    assert job is not None and job.job_id == job_id
    assert (job.status, job.label) == ("running", agent.WAITING)


@pytest.mark.parametrize(
    ("action", "args"),
    [
        ("shell", {}),
        ("rollback", {"backup": "$(reboot)"}),
        ("deploy", {"rolling": "yes"}),
        ("destroy", {}),
        ("catalog", {"provider": "--yes"}),
    ],
)
async def test_what_the_agent_would_refuse_is_never_queued(
    redis: FakeRedis, action: str, args: dict[str, str]
) -> None:
    with pytest.raises(RefusedError):
        await agent.enqueue(action, args, "ada")
    assert not redis.lists


async def test_the_agent_listens_while_its_heartbeat_is_there(redis: FakeRedis) -> None:
    assert await agent.agent() is None
    redis.strings[agent.HEARTBEAT] = json.dumps({"providers": ["digitalocean"]})
    beat = await agent.agent()
    assert beat is not None and beat["providers"] == ["digitalocean"]


async def test_a_catalog_fetch_leaves_the_newest_job_alone(redis: FakeRedis) -> None:
    """Asked for in the background, so the panel keeps showing the deploy
    (or provision) it was showing."""
    shown = await agent.enqueue("rollback", BACKUP, "ada")
    await agent.enqueue("catalog", CATALOG, "ada")
    assert redis.strings[agent.LAST] == shown


async def test_what_the_agent_keeps_is_read_back_while_it_lasts(
    redis: FakeRedis,
) -> None:
    assert await agent.kept("catalog", CATALOG) is None
    sold = {"currency": "USD", "sizes": [], "regions": []}
    redis.strings[kept_key("catalog", CATALOG)] = json.dumps(sold)
    assert await agent.kept("catalog", CATALOG) == sold


async def test_only_a_deploy_job_is_shown(redis: FakeRedis) -> None:
    await RedisJobStore(redis).create("j1", "documents-extract:5", "Reading")
    redis.strings[agent.LAST] = "j1"
    assert await agent.job() is None


def test_each_providers_token_is_a_secret_like_any_other() -> None:
    """Declared from the provider table (a cloud's, and a DNS provider's
    with one token: Porkbun's pair is ``porkbun_keys``), read from ``.env``
    (a setting) or the secrets store, and listed on Overseer > Secrets."""
    tokens = {p.token for p in hosting.PROVIDERS if p.token}
    assert {"DIGITALOCEAN_TOKEN", "HCLOUD_TOKEN", "CLOUDFLARE_API_TOKEN"} <= tokens
    assert {s.name for s in agent.SECRETS} == tokens
    assert tokens <= set(type(settings).model_fields)
    assert agent.__name__ in secrets.OWNERS


async def test_a_token_is_checked_with_its_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for entry in agent.SECRETS:
        assert entry.verify is not None and not entry.is_needed()
        sent = answering(monkeypatch, 200)
        await entry.verify(TOKEN)
        assert sent[0].method == "GET"
        assert sent[0].headers["authorization"] == f"Bearer {TOKEN}"
        answering(monkeypatch, 401)
        with pytest.raises(secrets.SecretRejectedError):
            await entry.verify(TOKEN)


@pytest.mark.parametrize(
    ("action", "args", "held", "sent"),
    [
        ("catalog", CATALOG, TOKEN, TOKEN),
        ("destroy", {"confirm": "my-app"}, TOKEN, TOKEN),  # the server's provider's
        ("deploy", {}, TOKEN, None),  # needs no token
        ("rollback", BACKUP, TOKEN, None),
        ("catalog", CATALOG, None, None),  # the agent's own, if it has one
    ],
)
async def test_a_request_carries_the_apps_token_only_where_it_needs_one(
    redis: FakeRedis,
    store: FakeStore,
    monkeypatch: pytest.MonkeyPatch,
    action: str,
    args: dict[str, str],
    held: str | None,
    sent: str | None,
) -> None:
    """Beside its args, and never on its job, which Overseer shows."""
    record = {"provision": {"provider": "digitalocean", "server_name": "my-app"}}
    monkeypatch.setattr(hosting, "deploy_config", lambda *_: record)
    if held:
        store.values["DIGITALOCEAN_TOKEN"] = held

    await agent.enqueue(action, args, "ada")

    request = _sent(redis)
    assert (request["args"], request.get("token")) == (args, sent)
    assert ("token" in request) is (sent is not None)
    assert TOKEN not in json.dumps(redis.hashes)


async def test_a_malformed_token_is_refused_before_it_is_sent(
    redis: FakeRedis, store: FakeStore
) -> None:
    store.values["DIGITALOCEAN_TOKEN"] = "pasted with a space"
    with pytest.raises(RefusedError) as refused:
        await agent.enqueue("catalog", CATALOG, "ada")
    assert "pasted" not in str(refused.value)
    assert not redis.lists


async def test_a_queued_request_is_never_peeked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A provision's request carries the provider token until the agent
    takes it, so Overseer > Redis names the list but never reads it."""

    def no_client(db: int = 0) -> Any:
        raise AssertionError("the requests list was read")

    monkeypatch.setattr(redis_keys, "redis_client", no_client)
    index = next(
        i for i, f in enumerate(redis_keys.families()) if f.pattern == agent.REQUESTS
    )
    peeked = await redis_facts.detail(index)
    assert peeked is not None and peeked.rows == []
