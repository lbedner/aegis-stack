"""Overseer ships with the web frontend, not with auth: auth adds sign-in
and admins-only when it is there. Without it Overseer is open to read, and
its writes are the local dev build's alone (``operator_refusal``)."""

from __future__ import annotations

import ast
from typing import Any

import pytest

from aegis.core.services import SERVICES
from tests.core._compose import render
from tests.core._templates import APP

WEB = "app/components/web_frontend"
# What auth removes from a web frontend without it: its own pages only.
AUTHS_OWN = {
    f"{WEB}/templates/pages/auth",
    f"{WEB}/templates/pages/overseer/auth",
    f"{WEB}/templates/pages/overseer/login.html",
    f"{WEB}/templates/pages/overseer/forbidden.html",
    f"{WEB}/templates/components/auth_macros.html",
    f"{WEB}/static/js/auth.js",
    f"{WEB}/overseer_auth.py",
    f"{WEB}/routes/partials/overseer_auth.py",
    "tests/web/test_login_refusals.py",
    "tests/web/test_auth_js_streams.py",
    "tests/web/test_overseer_auth.py",
    "tests/web/test_overseer_admin_gate.py",
}


def test_auth_takes_only_its_own_pages_with_it() -> None:
    removed = set(SERVICES["auth"].files.extras["include_htmx"])
    assert removed <= AUTHS_OWN, sorted(removed - AUTHS_OWN)


def test_the_pages_mount_overseer_without_auth() -> None:
    pages = render(
        f"{WEB}/routes/pages.py.jinja", include_htmx=True, include_auth=False
    )
    ast.parse(pages)
    assert "overseer_routes.router" in pages
    assert "Depends(overseer_gate)" in pages


def test_the_write_apis_mount_without_auth() -> None:
    routing = render(
        "app/components/backend/api/routing.py.jinja",
        include_deploy=True,
        include_secrets=True,
        include_database=True,
        include_auth=False,
    )
    assert "include_router(deploy_router" in routing
    assert "include_router(secrets_router" in routing
    for router in ("deploy", "secrets"):
        source = (APP / f"components/backend/api/{router}/router.py").read_text()
        assert "app.services.auth" not in source, router


@pytest.mark.parametrize(
    "answers",
    [
        {"include_secrets": True, "include_database": True},
        {"include_insights": True, "include_database": True},
    ],
)
def test_what_encrypts_brings_its_own_cryptography(answers: dict[str, Any]) -> None:
    """The secrets store and insights encrypt at rest (``app.core.encryption``);
    without auth nothing else installs ``cryptography`` for them."""
    pyproject = render("pyproject.toml.jinja", include_auth=False, **answers)
    assert '"cryptography>=' in pyproject
