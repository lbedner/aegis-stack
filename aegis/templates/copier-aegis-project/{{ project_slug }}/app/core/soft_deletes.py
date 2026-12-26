"""A table whose deleted rows are kept, marked with when. Read it through
``live`` (``app.services.shared.queries``), which leaves them out: the
``query`` pattern holds every new read to it."""

from datetime import datetime

from sqlmodel import SQLModel


class SoftDeletes(SQLModel):
    """A row deleted is a row with ``deleted_at`` set."""

    deleted_at: datetime | None = None
