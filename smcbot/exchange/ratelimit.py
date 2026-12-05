import asyncio
import math
import random
import time


class TokenBucket:
    def __init__(self, rate_per_sec: float, capacity: float):
        if (not all(math.isfinite(v) for v in (rate_per_sec, capacity))
                or rate_per_sec <= 0 or capacity <= 0):
            raise ValueError("rate dan capacity harus positif")
        self._rate = rate_per_sec
        self._capacity = capacity
        self._tokens = capacity
        self._updated = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self, amount: float = 1.0) -> None:
        if not math.isfinite(amount) or amount <= 0 or amount > self._capacity:
            raise ValueError("amount di luar capacity")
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


class WindowLimiter:
    """Atomically reserve every applicable rolling-window quota before signing."""
    def __init__(self, clock=None, sleep=None):
        from collections import defaultdict, deque
        self._history = defaultdict(deque)
        self._rules = {}
        self._lock = asyncio.Lock()
        self._clock = clock or time.monotonic
        self._sleep = sleep or asyncio.sleep
        self._deferred_until = 0.0

    def defer(self, seconds):
        if not math.isfinite(seconds) or seconds <= 0:
            raise ValueError("defer tidak valid")
        self._deferred_until = max(self._deferred_until, self._clock() + seconds)

    async def acquire_windows(self, rules):
        if not rules or len({key for key, _, _ in rules}) != len(rules):
            raise ValueError("quota rules kosong/duplikat")
        for key, count, seconds in rules:
            if type(count) is not int or count <= 0 or not math.isfinite(seconds) or seconds <= 0:
                raise ValueError("quota rule tidak valid")
            if key in self._rules and self._rules[key] != (count, seconds):
                raise ValueError("quota policy berubah")
            self._rules[key] = (count, seconds)
        while True:
            async with self._lock:
                now = self._clock()
                wait = max(0.0, self._deferred_until - now)
                for key, count, seconds in rules:
                    history = self._history[key]
                    while history and history[0] <= now - seconds:
                        history.popleft()
                    if len(history) >= count:
                        wait = max(wait, history[0] + seconds - now)
                if wait <= 0:
                    for key, _, _ in rules:
                        self._history[key].append(now)
                    return
            await self._sleep(wait)


def shared_private_limiter():
    loop = asyncio.get_running_loop()
    limiter = getattr(loop, "_smcbot_private_quota", None)
    if limiter is None:
        limiter = WindowLimiter()
        loop._smcbot_private_quota = limiter
    return limiter
