"""``rag search`` prints brackets as written instead of parsing Rich markup."""

from types import SimpleNamespace

import pytest

from app.cli.rag import search as search_cmd
from app.services.rag.models import SearchResult
from tests._cli import printed


def _stub_search(monkeypatch: pytest.MonkeyPatch) -> None:
    results = [
        SearchResult(
            content="def g(x: list[str]) -> dict[str, int]:\n    return {}",
            metadata={
                "source": "/tmp/p[1]/a[1].py",
                "file_name": "a[1].py",
            },
            score=0.9123,
            rank=1,
            matched=["m[str]"],
        ),
        SearchResult(
            content='"""Close [/dim] marker."""',
            metadata={
                "source": "/tmp/s[/dim]/b.py",
                "file_name": "b[/dim].py",
            },
            score=0.8012,
            rank=2,
            matched=["k[/dim]"],
        ),
    ]

    async def ready() -> None:
        return None

    async def search(
        query: str, collection_name: str, top_k: int
    ) -> list[SearchResult]:
        return results

    monkeypatch.setattr(search_cmd, "ensure_ready", ready)
    monkeypatch.setattr(
        search_cmd,
        "get_rag_service",
        lambda: SimpleNamespace(search=search),
    )


@pytest.mark.parametrize("extra_args", [[], ["--content"]])
def test_search_prints_bracketed_text_and_closing_tags_as_written(
    monkeypatch: pytest.MonkeyPatch, extra_args: list[str]
) -> None:
    _stub_search(monkeypatch)

    out = printed("rag", "search", "q[str]", "-c", "code[1]", *extra_args)

    for expected in (
        "q[str]",
        "code[1]",
        "list[str]",
        "dict[str, int]",
        "m[str]",
        "a[1].py",
        "/tmp/p[1]/a[1].py",
        "[/dim]",
        "k[/dim]",
        "b[/dim].py",
        "/tmp/s[/dim]/b.py",
    ):
        assert expected in out


def test_search_error_with_closing_tag_exits_cleanly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def ready() -> None:
        return None

    async def fail(query: str, collection_name: str, top_k: int) -> list[SearchResult]:
        raise RuntimeError("bad [/dim] text")

    monkeypatch.setattr(search_cmd, "ensure_ready", ready)
    monkeypatch.setattr(
        search_cmd,
        "get_rag_service",
        lambda: SimpleNamespace(search=fail),
    )

    out = printed("rag", "search", "q", "-c", "code", code=1)
    assert "bad [/dim] text" in out
