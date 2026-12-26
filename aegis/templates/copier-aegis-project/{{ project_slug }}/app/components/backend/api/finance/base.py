"""What the finance sub-routers share."""

from collections.abc import AsyncIterator

from fastapi import status

from app.components.backend.api.utils import value_errors_as
from app.services.finance.utils import UnknownRowError

_NOT_FOUND = "Account not found"

_MAX_IMPORT_BYTES = 10 * 1024 * 1024  # 10 MB


_INVESTMENT_IMPORT_PROFILES = ("optum",)


async def rows_are_the_callers() -> AsyncIterator[None]:
    """Every finance route: what it finds to be no row of the caller's is a
    404 (``UnknownRowError``)."""
    with value_errors_as(status.HTTP_404_NOT_FOUND, UnknownRowError):
        yield
