import asyncio
import time

import httpx

from smcbot.exchange.errors import ApiHttpError
from smcbot.exchange.ratelimit import backoff_delay

TRANSIENT_HTTP_CODES = (429, 500, 502, 503, 504)


def is_transient(exc: Exception) -> bool:
    if isinstance(exc, httpx.TransportError | httpx.TimeoutException):
        return True
    if isinstance(exc, ApiHttpError):
        return exc.status_code in TRANSIENT_HTTP_CODES
    return False


class CircuitBreaker:
    def __init__(self, failure_threshold: int = 5, reset_after_sec: float = 60.0):
        if failure_threshold < 1:
            raise ValueError("failure_threshold minimal 1")
        self._threshold = failure_threshold
        self._reset_after = reset_after_sec
        self._failures = 0
        self._opened_at: float | None = None

    @property
    def failures(self) -> int:
        return self._failures

    def is_open(self, now: float | None = None) -> bool:
        if self._opened_at is None:
            return False
        now = now if now is not None else time.monotonic()
        if now - self._opened_at >= self._reset_after:
            self._opened_at = None
            self._failures = self._threshold - 1
            return False
        return True

    def remaining(self, now: float | None = None) -> float:
        if self._opened_at is None:
            return 0.0
        now = now if now is not None else time.monotonic()
        return max(0.0, self._reset_after - (now - self._opened_at))

    def record_success(self) -> None:
        self._failures = 0
        self._opened_at = None

    def record_failure(self, now: float | None = None) -> bool:
        self._failures += 1
        if self._failures >= self._threshold and self._opened_at is None:
            self._opened_at = now if now is not None else time.monotonic()
        return self._opened_at is not None


async def with_retry(
    operation,
    attempts: int = 4,
    base_delay: float = 0.5,
    on_retry=None,
):
    last_exc: Exception | None = None
    for attempt in range(attempts):
        try:
            return await operation()
        except Exception as exc:
            if not is_transient(exc) or attempt == attempts - 1:
                raise
            last_exc = exc
            delay = backoff_delay(attempt, base=base_delay)
            if on_retry is not None:
                on_retry(attempt, exc, delay)
            await asyncio.sleep(delay)
    raise last_exc if last_exc else RuntimeError("retry gagal tanpa pengecualian")
