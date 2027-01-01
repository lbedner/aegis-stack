"""Overseer > Deployments, for its tests: the dev build with a deploy agent
listening on a fake Redis, and what it is asked. A test file takes the
fixtures it uses by name (``client = deploy_page.client``)."""

import asyncio
from collections.abc import Callable
import json
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.components.deploy import agent
from app.components.deploy.protocol import PROTOCOL, kept_key
from app.components.web_frontend import overseer_deploy_form as deploy_form
from app.core import exposure
from app.core.config import settings
from app.services.system import hosting
from app.services.system.job_store import RedisJobStore
from tests._fake_redis import FakeRedis
from tests._fake_runtime import SERVER, FakeRuntime, off_cloud, use_runtime
from tests._secret_settings import FakeStore, use_store
from tests.web.dom import (
    one,
)
from tests.web.overseer import (
    page_html,
    sign_in,
    status_with,
)

PAGE = "/overseer/deployments"
NEW = f"{PAGE}/new"  # the steps to a new server
JOBS = f"{PAGE}/jobs"  # every deploy job, one picked whole
CARD = "#card-deploy"
BOX = {"host": "203.0.113.7", "user": "root", "path": "/opt/my-app"}
TOKEN = "dop_v1_from-the-app-wxyz"
CATALOG_URL = deploy_form.panel_path("catalog", "digitalocean")
READY = {"provider": "digitalocean", "server_name": "my-app", "status": "ready"}
PORKBUN = {
    "PORKBUN_API_KEY": "pk1_" + "a" * 24,
    "PORKBUN_SECRET_KEY": "sk1_" + "b" * 24,
}


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> FakeStore:
    """No provider token in ``.env``, and a secrets store to set one in."""
    for p in hosting.PROVISIONABLE:
        monkeypatch.setitem(settings.__dict__, p.token, None)
    return use_store(monkeypatch)


@pytest.fixture
def redis(app: FastAPI, monkeypatch: pytest.MonkeyPatch, store: FakeStore) -> FakeRedis:
    """The dev build, Redis present, an agent listening with a DigitalOcean
    token, the app holding none, and no deploy record yet."""
    sign_in(app, monkeypatch, status_with())
    monkeypatch.setattr(settings, "BUILD_ID", exposure.LOCAL)
    monkeypatch.setattr(agent, "has_redis", lambda: True)
    fake = FakeRedis()
    monkeypatch.setattr(agent, "_client", lambda: fake)
    beat = {
        "host": "laptop",
        "root": "/home/ada/my-app",
        "pid": 4242,
        "version": "0.16.0",
        "providers": ["digitalocean"],
        "actions": list(PROTOCOL["actions"]),
        "revision": PROTOCOL["revision"],
    }
    fake.strings[agent.HEARTBEAT] = json.dumps(beat)
    deployed(monkeypatch, {})
    return fake


@pytest.fixture
def client(redis: FakeRedis, app: FastAPI) -> TestClient:
    return TestClient(app)


@pytest.fixture
def server(redis: FakeRedis, monkeypatch: pytest.MonkeyPatch) -> None:
    """The project has its server, made and ready."""
    deployed(monkeypatch, {"server": BOX, "provision": READY})


def deployed(monkeypatch: pytest.MonkeyPatch, config: dict[str, Any]) -> None:
    """The project's ``.aegis/deploy.yml``, and this machine, off any cloud."""
    monkeypatch.setattr(hosting, "deploy_config", lambda *_: config)
    off_cloud(monkeypatch)
    use_runtime(monkeypatch, FakeRuntime(SERVER))


def heartbeat(redis: FakeRedis, change: Callable[[dict[str, Any]], Any]) -> None:
    """The listening agent's beat, changed."""
    beat = json.loads(redis.strings[agent.HEARTBEAT])
    change(beat)
    redis.strings[agent.HEARTBEAT] = json.dumps(beat)


def deploy_card(client: TestClient, page: str = NEW) -> Any:
    return one(page_html(client, page), CARD)


def ran_job(
    redis: FakeRedis,
    action: str,
    result: dict[str, Any],
    error: str = "",
    running: bool = False,
    started: str | None = None,
) -> str:
    """A deploy job, the newest: finished, failed with ``error``, or still
    ``running``; ``started`` then, if given."""
    store = RedisJobStore(redis)
    job_id = f"{action}0000000000000000000000000000"[:32]
    asyncio.run(store.create(job_id, f"deploy:{action}", "Waiting"))
    if running:
        redis.hashes[f"jobs:{job_id}"]["result"] = json.dumps(result)
    elif error:
        asyncio.run(store.fail(job_id, error))
        redis.hashes[f"jobs:{job_id}"]["result"] = json.dumps(result)
    else:
        asyncio.run(store.finish(job_id, result))
    if started:
        redis.hashes[f"jobs:{job_id}"]["started_at"] = started
    redis.strings[agent.LAST] = job_id
    return job_id


def queued(redis: FakeRedis) -> list[dict[str, Any]]:
    return [json.loads(raw) for raw in redis.lists.get(agent.REQUESTS, [])]


def keep(redis: FakeRedis, action: str, found: dict[str, Any], **args: str) -> None:
    """What the agent keeps for ``action``, as it leaves it in Redis."""
    redis.strings[kept_key(action, args)] = json.dumps(found)
