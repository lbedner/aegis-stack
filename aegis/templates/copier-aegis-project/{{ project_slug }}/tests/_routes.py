"""Requests a test makes of every route the app serves."""

from fastapi.routing import APIRoute


def filled_path(route: APIRoute) -> str:
    """``route``'s path with its parameters filled in."""
    path = route.path
    for name in route.param_convertors:
        path = path.replace("{" + name + ":path}", "x").replace("{" + name + "}", "1")
    return path
