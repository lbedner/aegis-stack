"""An error occurrence to store and the issue it makes, for the error
tracking tests (the ``store`` fixture is in conftest)."""

from datetime import UTC, datetime, timedelta

from app.services.system.errors.models import ErrorIssue, ErrorOccurrence


def occurrence(identity: str, seconds: int = 0, group: str = "same") -> ErrorOccurrence:
    return ErrorOccurrence(
        id=identity,
        fingerprint=group,
        timestamp=datetime.now(UTC) + timedelta(seconds=seconds),
        source_timestamp=None,
        ordinal=0,
        page="server",
        service="webserver",
        container_id="one",
        container_name="server",
        stream="stderr",
        level="error",
        logger=None,
        message="failed",
        exception_type="ValueError",
        traceback="ValueError: failed",
        fields={},
    )


def issue_of(only: ErrorOccurrence) -> ErrorIssue:
    """The issue whose one occurrence is ``only``."""
    return ErrorIssue(
        **only.model_dump(include=set(ErrorIssue.model_fields)),
        count=1,
        first_seen=only.timestamp,
        last_seen=only.timestamp,
        latest_id=only.id,
    )
