"""MCP tokens: the credential made for an outside assistant that reaches
the app beyond stdio. One home for making, finding and revoking them; the
API, the CLI and Overseer all come through here.

A token is its holder's: a person's with auth, the operator's (``None``)
without, whose calls act for ``MCP_OWNER_USER_ID`` (``http.py``). It
carries a scope, and the scope is the grant: ``read`` reaches the granted read tools, ``propose`` the proposals
too (``scoped``). No second permission system, and never a write. Only a
hash is kept, so the value is shown once, when it is made. Writes are
flushed, not committed: the caller's session (a request's, the CLI's)
commits them.
"""

from collections.abc import Iterable

from sqlalchemy.sql.elements import ColumnElement
from sqlmodel import col, delete, select, update
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.time import utcnow
from app.core.tokens import digest, mint
from app.core.tools import mcp_servable

from .models.tokens import McpToken

PREFIX = "mcp_"
# What each scope reaches, by the tools' effect.
SCOPES: dict[str, frozenset[str]] = {
    "read": frozenset({"read"}),
    "propose": frozenset({"read", "proposes"}),
}


def scoped(grant: Iterable[str], scope: str) -> list[str]:
    """The granted tools a token with ``scope`` may call."""
    return mcp_servable(grant, SCOPES[scope])


def _held_by(user_id: int | None) -> ColumnElement[bool]:
    """A token is ``user_id``'s; None is the operator's."""
    held = col(McpToken.user_id)
    return held.is_(None) if user_id is None else held == user_id


async def create(
    db: AsyncSession,
    user_id: int | None,
    name: str,
    scope: str,
    client_id: str | None = None,
) -> tuple[McpToken, str]:
    """A new token for ``user_id`` (None: the operator): its row, and its
    value (shown once). One signed in for ``client_id`` retires the one
    that client held before: a reconnect leaves one live token."""
    if scope not in SCOPES:
        raise ValueError(f"Unknown scope {scope!r}: one of {', '.join(SCOPES)}")
    if client_id is not None:
        await db.exec(
            update(McpToken)
            .where(
                _held_by(user_id),
                col(McpToken.client_id) == client_id,
                col(McpToken.revoked_at).is_(None),
            )
            .values(revoked_at=utcnow())
        )
    minted = mint(PREFIX)
    row = McpToken(
        user_id=user_id,
        name=name,
        scope=scope,
        token_hash=minted.digest,
        hint=minted.hint,
        client_id=client_id,
    )
    db.add(row)
    await db.flush()
    return row, minted.value


async def resolve(db: AsyncSession, value: str) -> McpToken | None:
    """The live token ``value`` is; None if it is unknown or revoked."""
    query = select(McpToken).where(
        McpToken.token_hash == digest(value), col(McpToken.revoked_at).is_(None)
    )
    return (await db.exec(query)).first()


async def used(db: AsyncSession, token_id: int) -> None:
    """Note token ``token_id``'s use, now (when it is ``use_due``)."""
    await db.exec(
        update(McpToken)
        .where(col(McpToken.id) == token_id)
        .values(last_used_at=utcnow())
    )


async def live(db: AsyncSession, user_id: int | None) -> list[McpToken]:
    """``user_id``'s unrevoked tokens, newest first."""
    query = (
        select(McpToken)
        .where(_held_by(user_id), col(McpToken.revoked_at).is_(None))
        .order_by(col(McpToken.id).desc())
    )
    return list((await db.exec(query)).all())


async def held(db: AsyncSession, token_id: int, user_id: int | None) -> McpToken | None:
    """``user_id``'s live token ``token_id``, or None."""
    row = await db.get(McpToken, token_id)
    if row is None or row.user_id != user_id or row.revoked_at is not None:
        return None
    return row


async def revoke(db: AsyncSession, token_id: int, user_id: int | None) -> bool:
    """Revoke ``user_id``'s token ``token_id``: it fails on its next use.
    False if they have no live token by that id."""
    row = await held(db, token_id, user_id)
    if row is None:
        return False
    row.revoked_at = utcnow()
    db.add(row)
    await db.flush()
    return True


async def forget_user(db: AsyncSession, user_id: int) -> None:
    """Drop every token ``user_id`` holds (live or revoked)."""
    await db.exec(delete(McpToken).where(_held_by(user_id)))
