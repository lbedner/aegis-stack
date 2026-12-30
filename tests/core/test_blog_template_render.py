"""Who may write to the blog, by how the app signs people in."""

import ast
from typing import Any

import pytest

from tests.core._compose import assigned, render

ROUTER = "app/components/backend/api/blog/router.py.jinja"
PUBLIC = {("get", "/posts"), ("get", "/posts/{slug}"), ("get", "/tags")}


@pytest.mark.parametrize(
    ("answers", "writer"),
    [
        ({}, None),
        ({"include_auth": True}, "get_current_active_user"),
        (
            {"include_auth": True, "include_auth_rbac": True},
            "require_role('admin', 'moderator')",
        ),
    ],
)
def test_every_route_but_the_public_reads_takes_a_writer(
    answers: dict[str, Any], writer: str | None
) -> None:
    source = render(ROUTER, include_blog=True, **answers)
    taken: dict[tuple[str, str], bool] = {}
    for node in ast.parse(source).body:
        if isinstance(node, ast.AsyncFunctionDef | ast.FunctionDef):
            for route in node.decorator_list:
                assert isinstance(route, ast.Call)
                assert isinstance(route.func, ast.Attribute)
                path = ast.literal_eval(route.args[0])
                asks = [ast.unparse(each) for each in node.args.defaults]
                taken[route.func.attr, path] = "Depends(require_blog_writer)" in asks

    assert taken.keys() > PUBLIC
    assert taken == {route: bool(writer) and route not in PUBLIC for route in taken}

    named = assigned(source, "require_blog_writer")
    assert (named and ast.unparse(named)) == writer
