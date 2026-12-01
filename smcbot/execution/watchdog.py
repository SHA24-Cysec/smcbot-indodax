import asyncio
import time


class Heartbeat:
    def __init__(self):
        self._beats: dict[str, float] = {}

    def beat(self, name: str, now: float | None = None) -> None:
        self._beats[name] = now if now is not None else time.monotonic()

    def stale(self, older_than_sec: float, now: float | None = None) -> list[str]:
        now = now if now is not None else time.monotonic()
        return [
            name
            for name, last in self._beats.items()
            if now - last > older_than_sec
        ]

    def names(self) -> list[str]:
        return list(self._beats.keys())

    def remove(self, name: str) -> None:
        self._beats.pop(name, None)


async def watchdog_loop(
    heartbeat: Heartbeat,
    stale_after_sec: float,
    check_interval_sec: float,
    logger,
    stop_event: asyncio.Event,
    notifier=None,
) -> None:
    alerted: set[str] = set()
    while not stop_event.is_set():
        stale = heartbeat.stale(stale_after_sec)
        for name in stale:
            if name not in alerted:
                alerted.add(name)
                logger.log(
                    "API_ERROR",
                    {"watchdog": "worker_macet", "worker": name},
                    level="ERROR",
                )
                if notifier is not None:
                    await notifier.send(f"smcbot: worker {name} macet, periksa bot")
        for name in list(alerted):
            if name not in stale:
                alerted.discard(name)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=check_interval_sec)
        except TimeoutError:
            continue


async def deadman_loop(
    private_client,
    pairs_getter,
    countdown_ms: int,
    interval_sec: float,
    logger,
    stop_event: asyncio.Event,
) -> None:
    joined = ""
    while not stop_event.is_set():
        pairs = pairs_getter()
        joined = ",".join(sorted(pairs))
        if joined:
            try:
                await private_client.countdown_cancel_all(joined, countdown_ms)
            except Exception as exc:
                logger.log(
                    "API_ERROR",
                    {"deadman": str(exc)},
                    level="WARNING",
                )
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval_sec)
        except TimeoutError:
            continue
    if joined:
        try:
            await private_client.countdown_cancel_all(joined, 0)
        except Exception as exc:
            logger.log("API_ERROR", {"deadman_stop": str(exc)}, level="WARNING")
