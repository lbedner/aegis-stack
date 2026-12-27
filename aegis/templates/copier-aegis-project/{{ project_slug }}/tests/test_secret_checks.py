"""Each owner's ``needed`` and ``verify``: which keys the enabled config
reads, and the one cheap call that tells a working key from a typo.
Owners this stack does not have are skipped."""

from importlib import import_module
from types import ModuleType
from typing import NamedTuple

import pytest

from app.core import secrets
from app.core.config import settings
from tests._fake_dns import resend_domains
from tests._probe import answering

KEY = "key-0123456789abcd"


def _owner(path: str) -> ModuleType:
    try:
        return import_module(path)
    except ImportError:
        pytest.skip(f"{path} is not in this stack")


def _entry(module: ModuleType, name: str) -> secrets.Secret:
    """The declaration of ``name``; skipped where its setting is not
    generated (a source or provider this stack left out)."""
    if name not in type(settings).model_fields:
        pytest.skip(f"{name} is not generated in this stack")
    return next(s for s in module.SECRETS if s.name == name)


def test_only_the_active_ai_providers_key_is_needed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _owner("app.services.ai.domains.llm.provider_management")
    monkeypatch.setitem(settings.__dict__, "AI_PROVIDER", "openai")
    needed = {s.name for s in module.SECRETS if s.is_needed()}
    assert needed == {"OPENAI_API_KEY"}
    monkeypatch.setitem(settings.__dict__, "AI_PROVIDER", "ollama")
    assert not any(s.is_needed() for s in module.SECRETS)


def test_an_ai_key_is_offered_where_its_sdk_is_installed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _owner("app.services.ai.domains.llm.provider_management")
    entry = _entry(module, "ANTHROPIC_API_KEY")
    monkeypatch.setitem(module.PROVIDER_MODULE_CHECKS, "anthropic", "no_such_sdk")
    assert not entry.offered()
    monkeypatch.setitem(module.PROVIDER_MODULE_CHECKS, "anthropic", "json")
    assert entry.offered()


def test_s3_credentials_are_listed_read_only() -> None:
    """Storage connects at startup from settings: listed, never set here."""
    module = _owner("app.components.storage.s3")
    for name in ("S3_ACCESS_KEY", "S3_SECRET_KEY"):
        assert not _entry(module, name).live


def test_every_owner_is_registered() -> None:
    assert {
        "app.services.ops.adapters.porkbun_keys",
        "app.services.rag.config",
        "app.components.storage.s3",
        "app.services.finance.adapters.providers.plaid_keys",
        "app.services.finance.adapters.providers.snaptrade",
        "app.services.insights.adapters.collectors.base",
    } <= set(secrets.OWNERS)


class Check(NamedTuple):
    """How one key is told from a typo: the request its ``verify`` sends
    (``asks``, and what is in its headers or body), the answers it takes
    for working and for refused, and the setting it is checked with."""

    owner: str
    name: str
    asks: str
    carries: tuple[str, ...] = ()
    works: tuple[int, str] = (200, "{}")
    refused: tuple[int, str] = (401, "")
    pair: tuple[str, str] | None = None
    needed: bool | None = None  # None: only what else is configured says


CHECKS = [
    Check(
        "app.services.ai.domains.llm.provider_management",
        "ANTHROPIC_API_KEY",
        "GET https://api.anthropic.com/",
        (f"'x-api-key': '{KEY}'",),
    ),
    # A key that may only send answers so: it works.
    Check(
        "app.services.comms.adapters.resend.messages",
        "RESEND_API_KEY",
        "GET https://api.resend.com/",
        works=(401, '{"name": "restricted_api_key"}'),
        refused=(401, '{"name": "validation_error"}'),
        needed=True,
    ),
    Check(
        "app.services.comms.adapters.twilio.client",
        "TWILIO_AUTH_TOKEN",
        "/Accounts/AC123.json",
        pair=("TWILIO_ACCOUNT_SID", "AC123"),
    ),
    # A restricted key may not read this: it works.
    Check(
        "app.services.payment.adapters.providers.stripe",
        "STRIPE_SECRET_KEY",
        "GET https://api.stripe.com/",
        works=(403, ""),
        needed=True,
    ),
    Check(
        "app.services.ops.adapters.porkbun_keys",
        "PORKBUN_API_KEY",
        "/ping",
        ('"apikey"', "sk1_pair"),
        works=(200, '{"status": "SUCCESS"}'),
        refused=(400, '{"status": "ERROR"}'),
        pair=("PORKBUN_SECRET_KEY", "sk1_pair"),
        needed=False,
    ),
    Check(
        "app.services.rag.config",
        "HF_TOKEN",
        "GET https://huggingface.co/",
        (f"Bearer {KEY}",),
        needed=False,
    ),
    Check(
        "app.services.finance.adapters.providers.plaid_keys",
        "PLAID_SECRET",
        "/institutions/get",
        refused=(400, '{"error_code": "INVALID_API_KEYS"}'),
        pair=("PLAID_CLIENT_ID", "client-1"),
    ),
    Check(
        "app.services.insights.adapters.collectors.base",
        "INSIGHT_GITHUB_TOKEN",
        "GET https://api.github.com/",
    ),
    Check(
        "app.services.insights.adapters.collectors.base",
        "INSIGHT_PLAUSIBLE_API_KEY",
        "",
        pair=("INSIGHT_PLAUSIBLE_SITES", "example.com"),
    ),
]


@pytest.mark.parametrize("check", CHECKS, ids=lambda c: c.name)
async def test_a_key_is_checked_with_one_call_to_its_provider(
    monkeypatch: pytest.MonkeyPatch, check: Check
) -> None:
    entry = _entry(_owner(check.owner), check.name)
    assert entry.verify is not None
    if check.needed is not None:
        assert entry.is_needed() is check.needed
    if check.pair:
        name, value = check.pair
        monkeypatch.setitem(settings.__dict__, name, "")
        with pytest.raises(secrets.SecretUncheckedError, match=name):
            await entry.verify(KEY)
        monkeypatch.setitem(settings.__dict__, name, value)

    sent = answering(monkeypatch, *check.works)
    await entry.verify(KEY)
    (request,) = sent
    assert check.asks in f"{request.method} {request.url}"
    carried = f"{dict(request.headers)} {request.content.decode()}"
    assert [part for part in check.carries if part not in carried] == []

    answering(monkeypatch, *check.refused)
    with pytest.raises(secrets.SecretRejectedError):
        await entry.verify(KEY)


async def test_the_from_address_offers_verified_domains_and_checks_its_own(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _owner("app.services.comms.adapters.resend.messages")
    entry = _entry(module, "RESEND_FROM_EMAIL")
    assert entry.choices is not None and entry.verify is not None
    resend_domains(
        monkeypatch, ("mail.example.com", "verified"), ("new.example.com", "pending")
    )
    assert await entry.choices() == [
        ("hello@mail.example.com", "mail.example.com (verified in Resend)")
    ]
    await entry.verify("My App <hello@mail.example.com>")
    with pytest.raises(secrets.SecretRejectedError, match="not verified"):
        await entry.verify("hello@new.example.com")
    with pytest.raises(secrets.SecretRejectedError, match="not a domain"):
        await entry.verify("hello@elsewhere.com")


async def test_twilio_offers_the_accounts_numbers_and_services(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    module = _owner("app.services.comms.adapters.twilio.client")
    number = SimpleNamespace(phone_number="+15550001111", friendly_name="Main line")
    service = SimpleNamespace(sid="MG123", friendly_name="Alerts")
    client = SimpleNamespace(
        incoming_phone_numbers=SimpleNamespace(list=lambda **_: [number]),
        messaging=SimpleNamespace(
            v1=SimpleNamespace(services=SimpleNamespace(list=lambda **_: [service]))
        ),
    )
    monkeypatch.setattr(module, "Client", lambda sid, token: client)
    monkeypatch.setitem(settings.__dict__, "TWILIO_ACCOUNT_SID", None)
    monkeypatch.setitem(settings.__dict__, "TWILIO_AUTH_TOKEN", None)
    phone = _entry(module, "TWILIO_PHONE_NUMBER")
    assert phone.choices is not None
    with pytest.raises(secrets.SecretUncheckedError):
        await phone.choices()
    monkeypatch.setitem(settings.__dict__, "TWILIO_ACCOUNT_SID", "AC1")
    monkeypatch.setitem(settings.__dict__, "TWILIO_AUTH_TOKEN", "tok")
    assert await phone.choices() == [("+15550001111", "Main line")]
    services = _entry(module, "TWILIO_MESSAGING_SERVICE_SID")
    assert services.choices is not None
    assert await services.choices() == [("MG123", "Alerts")]
