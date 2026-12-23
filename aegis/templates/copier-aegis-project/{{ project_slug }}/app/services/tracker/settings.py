"""Tracker settings, inherited by ``Settings`` so they load from ``.env``
like every other."""

from typing import Annotated

from pydantic_settings import BaseSettings

from app.core.configurable import Configurable

OWNER = "service_tracker"


class TrackerSettings(BaseSettings):
    # Repos kept in sync, comma-separated. More are added over the API or
    # with ``tracker add``; one named here stays until it is taken out here.
    TRACKER_GITHUB_REPOS: Annotated[
        str,
        Configurable(OWNER, "GitHub repos kept in sync (owner/repo, comma-separated)"),
    ] = ""
    # A fine-grained token with read-only Issues and Metadata, for a source
    # whose owner has not connected a GitHub account.
    TRACKER_GITHUB_TOKEN: str | None = None
