"""The web frontend's routes: tagged, out of the API schema, never shadowed."""

from collections import Counter

from fastapi import FastAPI
from fastapi.params import Form
from fastapi.routing import APIRoute

from app.components.web_frontend.main import create_web_frontend_app
from app.core.app_routes import api_routes


def _web_routes() -> list[APIRoute]:
    app = FastAPI()
    app.include_router(create_web_frontend_app())
    return api_routes(app.routes)


def test_overseer_routes_are_tagged_overseer_and_the_rest_web() -> None:
    for route in _web_routes():
        expected = "overseer" if "/overseer" in route.path else "web"
        assert route.tags == [expected], route.path


def test_a_text_field_left_blank_reaches_its_handler() -> None:
    """FastAPI answers a blank required field with raw JSON; with a default
    of "" the handler says what is wrong in the form."""
    required = [
        f"{route.path}: {field.name}"
        for route in _web_routes()
        for field in route.dependant.body_params
        if isinstance(field.field_info, Form)
        and field.field_info.annotation is str
        and field.field_info.is_required()
    ]
    assert required == []


def test_no_web_route_is_published_in_the_api_schema() -> None:
    published = [r.path for r in _web_routes() if r.include_in_schema]
    assert published == []


def test_no_two_routes_share_a_method_and_path(app: FastAPI) -> None:
    pairs = Counter(
        (method, route.path)
        for route in api_routes(app.routes)
        for method in route.methods or ()
    )
    assert [pair for pair, n in pairs.items() if n > 1] == []
