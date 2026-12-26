"""The two routes that make a voice profile, held to what every create is."""

from typing import Any, ClassVar

from fastapi.testclient import TestClient
import pytest

# Profiles are kept in a database, which also ships ``tests/_crud.py``.
pytest.importorskip("app.services.ai.domains.voice.design")

from tests._crud import AnOperators, Creates  # noqa: E402

PROFILES = "/api/v1/voice/design/profiles"


class TestVoiceProfiles(AnOperators, Creates):
    path = PROFILES
    needs = {"name": "Narrator"}
    refuses = ({"name": ""},)
    shared = True
    anyone_reads = True  # the list is open, as the voice overview is


class TestVoiceProfileCopies(AnOperators, Creates):
    """A copy takes nothing but the profile it is of."""

    path = PROFILES + "/{profile_id}/duplicate"
    listed_at = PROFILES
    needs: ClassVar[dict[str, Any]] = {}
    shared = True
    anyone_reads = True

    def within(self, caller: TestClient) -> dict[str, Any]:
        return {"profile_id": caller.get(PROFILES).json()[0]["id"]}
