"""The dashboard's cached payload (``/insights/all``)."""

from typing import Any

import pytest

from app.core.cache import get_cache
from app.core.config import settings
from app.services.insights.constants import all_insights_key, project_insights_key


async def test_the_endpoint_keeps_what_it_read(
    async_client_with_db: Any, auth_headers: dict[str, str]
) -> None:
    def read() -> Any:
        response = async_client_with_db.get(
            "/api/v1/insights/all", headers=auth_headers
        )
        assert response.status_code == 200
        return response.json()

    cache = get_cache()
    await cache.clear()
    first = read()
    assert await cache.get(all_insights_key()) is not None

    await cache.set(all_insights_key(), {**first, "sources": []})
    assert read()["sources"] == []
    await cache.clear()


def test_a_payload_is_the_builds_that_made_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """A deploy changes what a payload holds, and the old one is served until
    it expires: new code must not read what old code wrote."""

    def keys(build: str) -> set[str]:
        monkeypatch.setattr(settings, "BUILD_ID", build)
        return {all_insights_key(), project_insights_key(1), project_insights_key(2)}

    assert len(keys("one")) == 3
    assert not keys("one") & keys("two")
