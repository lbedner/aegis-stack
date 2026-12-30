"""The auth endpoints' rate limits read their settings on each check, so a
limit saved in the Overseer applies once the process has booted."""

from fastapi import HTTPException, Request
import pytest

from app.components.backend.security import rate_limit
from app.components.backend.security.rate_limit import RateLimiter
from app.core.config import settings


def _request() -> Request:
    return Request({"type": "http", "headers": [], "client": ("10.0.0.1", 1)})


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The time the limiter reads, to move."""
    now = [0.0]
    monkeypatch.setattr(rate_limit.time, "time", lambda: now[0])
    return now


@pytest.fixture
def limiter(monkeypatch: pytest.MonkeyPatch, clock: list[float]) -> RateLimiter:
    """One made before its limit was changed: one request in 60 seconds."""
    made = RateLimiter("RATE_LIMIT_LOGIN_MAX", "RATE_LIMIT_LOGIN_WINDOW")
    monkeypatch.setattr(settings, "RATE_LIMIT_LOGIN_MAX", 1)
    monkeypatch.setattr(settings, "RATE_LIMIT_LOGIN_WINDOW", 60)
    return made


def test_a_limit_changed_after_import_applies_and_says_when_to_try_again(
    limiter: RateLimiter,
) -> None:
    limiter.check(_request())
    with pytest.raises(HTTPException) as refused:
        limiter.check(_request())
    assert refused.value.status_code == 429
    assert refused.value.headers == {"Retry-After": "60"}


def test_a_caller_refused_is_let_back_in_once_the_window_passed(
    limiter: RateLimiter, clock: list[float]
) -> None:
    """The refused attempts in between do not lengthen it."""
    limiter.check_key("me")
    for at in (30.0, 59.0):
        clock[0] = at
        with pytest.raises(HTTPException):
            limiter.check_key("me")
    clock[0] = 60.0
    limiter.check_key("me")


def test_a_bucket_can_be_any_key(limiter: RateLimiter) -> None:
    limiter.check_key("user:1")
    limiter.check_key("user:2")
    with pytest.raises(HTTPException):
        limiter.check_key("user:1")


def test_buckets_whose_window_passed_are_let_go(
    monkeypatch: pytest.MonkeyPatch, clock: list[float]
) -> None:
    """A key never seen again must not hold memory for the life of the
    process: one-off callers (or keys) would grow it without end."""
    monkeypatch.setattr(rate_limit, "SWEEP_AT", 2)
    limiter = RateLimiter("RATE_LIMIT_LOGIN_MAX", "RATE_LIMIT_LOGIN_WINDOW")
    for key, at in (("a", 0.0), ("b", 1.0), ("c", 10_000.0)):
        clock[0] = at
        limiter.check_key(key)
    assert set(limiter._requests) == {"c"}
