"""Where outside systems send what happened (``app.core.webhooks``).

Nobody signs in here: an event is let in by its signature, checked over the
body as it came before any of it is read.
"""

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel

from app.components.backend.api.utils import value_errors_as
from app.core import secrets, webhooks
from app.core.log import logger
from app.core.safe_fetch import read_bytes

router = APIRouter(prefix="/webhooks", tags=["webhooks"])

# Far more than an event about an issue or a check, and little enough to hold
# for a stranger: it is read before its signature can be checked.
MOST_BYTES = 1024 * 1024


class Taken(BaseModel):
    """``handed``: how many pieces of work it came to. None for a repeat, and
    for one nobody here listens for."""

    handed: int


async def _whole(request: Request) -> bytes | None:
    """The body, or None where it is past ``MOST_BYTES``: what it says of its
    size is believed only when that is too big."""
    said = request.headers.get("content-length", "")
    if said.isdecimal() and int(said) > MOST_BYTES:
        return None
    body = await read_bytes(request.stream(), MOST_BYTES + 1)
    return body if len(body) <= MOST_BYTES else None


async def _let_in(source: str, request: Request) -> tuple[webhooks.Source, bytes]:
    """The source and the body it sent, once that is known to be its own."""
    found = webhooks.source_named(source)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Nothing here listens to that")
    secret = await secrets.get(found.secret)
    if not secret:
        logger.warning("Webhook refused: no secret set", source=source)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, f"{found.secret} is not set")
    body = await _whole(request)
    if body is None:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "Too big an event")
    if not found.genuine(secret, request.headers, body):
        logger.warning("Webhook refused: wrong signature", source=source)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong signature")
    return found, body


@router.post("/{source}", status_code=status.HTTP_202_ACCEPTED)
async def receive(source: str, request: Request) -> Taken:
    """Take an event: it is checked, dropped if it came before, and what is to
    be done about it is queued."""
    found, body = await _let_in(source, request)
    with value_errors_as(status.HTTP_400_BAD_REQUEST):
        event = found.read(request.headers, body)
    return Taken(handed=await webhooks.take(found, event))
