"""``GraphQLClient``: the wire shape and the error mapping, over
``httpx.MockTransport``, the seam a consumer's test hands its fake to."""

import json
from typing import Any

import httpx
import pytest

from app.core.graphql import GraphQLClient, GraphQLError, GraphQLHTTPError

URL = "https://example.test/graphql"


async def _ask(
    answer: httpx.Response | Exception, *query: Any, **options: Any
) -> tuple[dict[str, Any], httpx.Request]:
    """A server's ``answer`` to one query, and the request it was sent."""
    sent: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        if isinstance(answer, Exception):
            raise answer
        return answer

    transport = httpx.MockTransport(respond)
    async with GraphQLClient(URL, transport=transport, **options) as client:
        data = await client.query(*(query or ("{ ok }",)))
    return data, sent[0]


async def test_posts_query_and_variables_and_returns_data() -> None:
    data, sent = await _ask(
        httpx.Response(200, json={"data": {"viewer": {"login": "octocat"}}}),
        "query { viewer { login } }",
        {"n": 1},
        headers={"Authorization": "Bearer t"},
    )

    assert data == {"viewer": {"login": "octocat"}}
    assert (sent.method, str(sent.url)) == ("POST", URL)
    assert json.loads(sent.content) == {
        "query": "query { viewer { login } }",
        "variables": {"n": 1},
    }
    assert sent.headers["authorization"] == "Bearer t"


async def test_omitted_variables_send_an_empty_object() -> None:
    """Servers accept a missing ``variables`` key, but some reject ``null``."""
    data, sent = await _ask(httpx.Response(200, json={"data": None}))

    assert json.loads(sent.content)["variables"] == {}
    assert data == {}


async def test_errors_array_raises_even_on_200() -> None:
    """GraphQL reports a resolver's failure with a 200 and ``errors``."""
    errors = [{"message": "Field 'nope' doesn't exist", "path": ["nope"]}]

    with pytest.raises(GraphQLError, match="nope") as exc:
        await _ask(httpx.Response(200, json={"data": None, "errors": errors}))

    assert exc.value.errors == errors


@pytest.mark.parametrize(
    ("answer", "status", "body"),
    [
        (httpx.Response(502, text="bad gateway"), 502, "bad gateway"),
        (httpx.ConnectError("refused"), None, "refused"),
    ],
)
async def test_no_answer_is_the_clients_own_error_never_httpxs(
    answer: httpx.Response | Exception, status: int | None, body: str
) -> None:
    with pytest.raises(GraphQLHTTPError) as exc:
        await _ask(answer)

    assert (exc.value.status, exc.value.body) == (status, body)
