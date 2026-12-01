import asyncio

import httpx
import pytest

from smcbot.exchange.errors import ApiHttpError, ApiValidationError
from smcbot.exchange.resilience import CircuitBreaker, is_transient, with_retry


def test_is_transient_classification():
    assert is_transient(httpx.ConnectError("x"))
    assert is_transient(ApiHttpError(429, "too many"))
    assert is_transient(ApiHttpError(503, "unavailable"))
    assert not is_transient(ApiHttpError(404, "not found"))
    assert not is_transient(ApiValidationError("bad"))
    assert not is_transient(ValueError("x"))


def test_circuit_breaker_opens_and_resets():
    breaker = CircuitBreaker(failure_threshold=2, reset_after_sec=0.05)
    assert not breaker.is_open()
    breaker.record_failure()
    assert not breaker.is_open()
    opened = breaker.record_failure()
    assert opened
    assert breaker.is_open()
    assert breaker.remaining() > 0

    import time

    time.sleep(0.06)
    assert not breaker.is_open()
    breaker.record_success()
    breaker.record_failure()
    assert not breaker.is_open()


def test_with_retry_retries_transient():
    calls = {"n": 0}

    async def op():
        calls["n"] += 1
        if calls["n"] < 3:
            raise httpx.ConnectError("boom")
        return "ok"

    result = asyncio.run(with_retry(op, attempts=3, base_delay=0.001))
    assert result == "ok"
    assert calls["n"] == 3


def test_with_retry_raises_non_transient_immediately():
    calls = {"n": 0}

    async def op():
        calls["n"] += 1
        raise ApiValidationError("fatal")

    with pytest.raises(ApiValidationError):
        asyncio.run(with_retry(op, attempts=5, base_delay=0.001))
    assert calls["n"] == 1


def test_with_retry_exhausts_attempts():
    async def op():
        raise httpx.ConnectError("boom")

    with pytest.raises(httpx.ConnectError):
        asyncio.run(with_retry(op, attempts=2, base_delay=0.001))
