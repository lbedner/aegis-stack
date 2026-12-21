"""An outside system's last read (``components.database.outside``): the nodes
and edges whatever reads it kept, in place of the read before."""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Column
from sqlmodel import Field, SQLModel

from app.core.time import utcnow


class OutsideSystem(SQLModel, table=True):
    """One outside system, by its name."""

    __tablename__ = "outside_system"

    name: str = Field(primary_key=True, max_length=64)
    nodes: list[dict[str, Any]] = Field(sa_column=Column(JSON, nullable=False))
    edges: list[dict[str, Any]] = Field(sa_column=Column(JSON, nullable=False))
    read_at: datetime = Field(default_factory=utcnow)
