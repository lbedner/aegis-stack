"""What a person sees of MCP: the Allow page a client's sign-in sends them
to (``mcp.oauth``), which app asks, what it may reach, Allow or Deny; and
Connected apps, those they let in, each to disconnect. Signed out, either
goes to the login first and comes back. Overseer > MCP is the operator's
view; this is anyone's, from the same rows (``ui_mcp.token_row``) and the
same revoke (``tokens.revoke``).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.mcp import oauth, tokens
from app.components.web_frontend.rendering import (
    columns,
    dialog,
    dialog_done,
    or_404,
    render,
    templates,
)
from app.components.web_frontend.routes.pages import _current_user_or_redirect
from app.core.db import get_async_db
from app.models.user import User
from app.services.auth.deps import get_current_active_user, get_optional_user
from app.services.system.ui_mcp import (
    SCOPE_ABOUT,
    SCOPE_LABELS,
    TOKEN_COLUMNS,
    token_row,
)

router = APIRouter()

APPS = "/connected-apps"
# The navbar links the page wherever the stack has it (base.html).
templates.env.globals["connected_apps_page"] = APPS
# Overseer's token columns, less the value's hint: an app is known by name.
APP_COLUMNS = tuple(c for c in TOKEN_COLUMNS if c[0] != "hint")
# No other site may frame the question, to have Allow clicked unseen.
UNFRAMED = {
    "Content-Security-Policy": "frame-ancestors 'none'",
    "X-Frame-Options": "DENY",
}


@router.get(f"{oauth.CONNECT}/{{ask_id}}", response_class=HTMLResponse)
async def connect_page(
    request: Request, ask_id: str, user: User | None = Depends(get_optional_user)
) -> Response:
    if bounce := _current_user_or_redirect(request, user):
        return bounce
    held = or_404(await oauth.asked(ask_id))
    return templates.TemplateResponse(
        request=request,
        name="pages/auth/connect.html",
        context={
            "client_name": held.client_name,
            "back": held.back,
            "local": held.local,
            "apps": APPS,
            "scopes": [
                (scope, SCOPE_LABELS[scope], SCOPE_ABOUT[scope])
                for scope in held.scopes
            ],
        },
        headers=UNFRAMED,
    )


@router.post(f"{oauth.CONNECT}/{{ask_id}}")
async def connect_answer(
    ask_id: str,
    user: User = Depends(get_current_active_user),
    scope: Annotated[str | None, Form()] = None,
) -> RedirectResponse:
    """Back to the client: allowed for ``scope``, its token ``user``'s, or
    denied (no scope)."""
    held = or_404(await oauth.asked(ask_id))
    if scope is not None and scope not in held.scopes:
        raise HTTPException(status_code=400, detail="Not a scope this app asked for")
    assert user.id is not None  # a signed-in user is a row
    return RedirectResponse(await oauth.answer(held, user.id, scope), status_code=303)


@router.get(APPS)
async def apps(
    request: Request,
    user: User | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_async_db),
) -> Response:
    """The apps the signed-in person let in, newest first."""
    if bounce := _current_user_or_redirect(request, user):
        return bounce
    assert user is not None
    rows = await tokens.live(db, user.id)
    return render(
        request,
        "pages/connected_apps.html",
        {
            "apps": [token_row(row.model_dump()) for row in rows],
            "app_columns": columns(APP_COLUMNS),
            "path": APPS,
        },
    )


@router.get(APPS + "/{token_id:int}/disconnect")
async def confirm_disconnect(
    request: Request,
    token_id: int,
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db),
) -> Response:
    row = or_404(await tokens.held(db, token_id, user.id))
    return dialog(
        request,
        "partials/confirm.html",
        title=f"Disconnect {row.name}?",
        body="It is refused from its next request. Connect it again any time.",
        url=f"{APPS}/{row.id}",
        label="Disconnect",
    )


@router.delete(APPS + "/{token_id:int}")
async def disconnect(
    token_id: int,
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db),
) -> Response:
    if not await tokens.revoke(db, token_id, user.id):
        raise HTTPException(status_code=404)
    await db.commit()
    return dialog_done(APPS, "Disconnected.")
