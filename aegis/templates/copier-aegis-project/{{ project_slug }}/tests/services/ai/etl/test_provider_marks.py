"""Each provider's org wears its brand's logo: filled at sync time from the
provider's homepage by the shared fetcher (``app.core.brand_icons``), once,
and only where the org has none. Lab avatars cover open-weight models;
this covers the API providers they never reach."""

import base64
from collections.abc import Iterable

import pytest
from sqlmodel import Session, select

from app.services.ai.domains.llm.etl import provider_marks
from app.services.ai.models import PROVIDERS
from app.services.ai.models.llm import LLMOrg
from app.services.ai.models.provider_names import provider_homepage


async def _filled(
    session: Session, monkeypatch: pytest.MonkeyPatch, *orgs: LLMOrg
) -> tuple[int, dict[str, str | None], list[str]]:
    """The marks attached to ``orgs``: how many, each org's after, and the
    homepages asked. Groq's gives no logo."""
    session.add_all(orgs)
    session.commit()
    asked: list[str] = []

    async def fetch(domains: Iterable[str]) -> dict[str, str | None]:
        asked.extend(domains)
        return {domain: None if "groq" in domain else "logo" for domain in domains}

    monkeypatch.setattr(provider_marks, "fetch_icons", fetch)
    filled = await provider_marks.attach_provider_marks(session)
    return filled, {o.slug: o.icon_b64 for o in session.exec(select(LLMOrg))}, asked


async def test_only_a_provider_without_a_mark_is_asked_for_one(
    etl_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    filled, icons, asked = await _filled(
        etl_session,
        monkeypatch,
        LLMOrg(slug="anthropic", name="Anthropic"),
        LLMOrg(slug="openai", name="OpenAI", icon_b64="already"),
        LLMOrg(slug="groq", name="groq"),
    )

    # A miss leaves the org its initial.
    assert icons == {"anthropic": "logo", "openai": "already", "groq": None}
    assert (filled, sorted(asked)) == (1, ["anthropic.com", "groq.com"])


async def test_an_engine_on_github_wears_the_mark_it_ships(
    etl_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """llama.cpp's homepage, and Splash's, is a GitHub repo (GitHub's
    logo), so the app ships the mark each one's own web UI wears, asks no
    one for it, and writes it over whatever an earlier sync stored."""
    filled, icons, asked = await _filled(
        etl_session,
        monkeypatch,
        LLMOrg(slug="llamacpp", name="llama.cpp", icon_b64="octocat"),
        LLMOrg(slug="splash", name="Splash", icon_b64="octocat"),
    )

    marks = [base64.b64decode(icon or "") for icon in icons.values()]
    assert all(mark.startswith(b"\x89PNG") for mark in marks) and len(set(marks)) == 2
    assert (filled, asked) == (2, [])


def test_every_provider_has_a_homepage() -> None:
    assert [p for p in PROVIDERS if not provider_homepage(p)] == []
