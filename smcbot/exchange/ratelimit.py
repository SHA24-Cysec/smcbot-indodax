import asyncio
import random
import time


class TokenBucket:
    def __init__(self, rate_per_sec: float, capacity: float):
        if rate_per_sec <= 0 or capacity <= 0:
            raise ValueError("rate dan capacity harus positif")
        self._rate = rate_per_sec
        self._capacity = capacity
        self._tokens = capacity
        self._updated = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self, amount: float = 1.0) -> None:
        async with self._lock:
            while True:
                now = time.monotonic()
                self._tokens = min(
                    self._capacity, self._tokens + (now - self._updated) * self._rate
                )
                self._updated = now
                if self._tokens >= amount:
                    self._tokens -= amount
                    return
                wait = (amount - self._tokens) / self._rate
                await asyncio.sleep(wait)


class RateLimiter:
    def __init__(self):
        self._buckets: dict[str, TokenBucket] = {}
        self._lock = asyncio.Lock()

    async def acquire(self, name: str, rate_per_sec: float, capacity: float) -> None:
        async with self._lock:
            bucket = self._buckets.get(name)
            if bucket is None:
                bucket = TokenBucket(rate_per_sec, capacity)
                self._buckets[name] = bucket
        await bucket.acquire()


def backoff_delay(attempt: int, base: float = 0.5, cap: float = 30.0) -> float:
    exp = min(cap, base * (2**attempt))
    return random.uniform(0, exp)
