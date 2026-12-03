"""Making a new Aegis stack, for an operator: what ``aegis init`` offers
and a selection checked, as the ``stack_menu`` tool answers each
(``app.services.system.stack_menu``). Behind ``get_admin_actor`` (open on
a stack without auth, as every operator route is)."""

from fastapi import APIRouter, Depends, HTTPException

from app.services.shared.deps import get_admin_actor
from app.services.system import stack_menu
from app.services.system.stack_menu import Blocked, Buildable, Menu, Part

router = APIRouter(
    prefix="/stack-menu",
    tags=["stack-menu"],
    dependencies=[Depends(get_admin_actor)],
)


@router.get("", response_model_exclude_none=True)
async def menu() -> Menu:
    """The menu in brief."""
    return stack_menu.menu()


@router.get("/check", response_model_exclude_none=True)
async def check(
    components: str | None = None,
    services: str | None = None,
    blueprint: str | None = None,
    python_version: str | None = None,
    name: str = stack_menu.DEFAULT_NAME,
) -> Buildable | Blocked:
    """A selection as ``aegis init`` takes it: its command and parts, or
    the rules it breaks."""
    return stack_menu.check(components, services, blueprint, python_version, name)


@router.get("/parts/{name}", response_model_exclude_none=True)
async def part(name: str) -> Part:
    """One component or service whole."""
    try:
        return stack_menu.part_named(name)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
