import asyncio
import time

from smcbot.exchange.private import _to_symbol
from smcbot.execution.reconcile import PREFIX_BOT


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


async def cancel_bot_orders(
    private_client,
    logger,
    pairs: list[str] | None = None,
) -> int:
    try:
        result = await private_client.open_orders()
    except Exception as exc:
        logger.log(
            "API_ERROR",
            {"deadman": f"gagal_baca_open_orders: {exc}"},
            level="WARNING",
        )
        return 0
    orders = result.get("orders", []) if isinstance(result, dict) else []
    wanted = {_to_symbol(pair) for pair in pairs} if pairs else None
    dibatalkan = 0
    for order in orders:
        if not isinstance(order, dict):
            continue
        client_order_id = order.get("client_order_id")
        if (
            not isinstance(client_order_id, str)
            or not client_order_id.startswith(PREFIX_BOT)
        ):
            continue
        symbol = str(order.get("symbol", "")).upper()
        if wanted is not None and symbol not in wanted:
            continue
        try:
            await private_client.cancel_order(
                symbol, int(order.get("order_id", 0)), str(order.get("type", ""))
            )
        except Exception as exc:
            logger.log(
                "API_ERROR",
                {"deadman": f"gagal_batalkan_order: {exc}"},
                level="WARNING",
            )
            continue
        dibatalkan += 1
    return dibatalkan


async def deadman_loop(
    private_client,
    heartbeat: Heartbeat,
    stale_after_sec: float,
    check_interval_sec: float,
    logger,
    stop_event: asyncio.Event,
) -> None:
    alerted: set[str] = set()
    while not stop_event.is_set():
        stale = set(heartbeat.stale(stale_after_sec))
        for name in sorted(stale - alerted):
            dibatalkan = await cancel_bot_orders(private_client, logger, pairs=[name])
            alerted.add(name)
            logger.log(
                "DEADMAN",
                {
                    "aksi": "cancel_order_worker_macet",
                    "pair": name,
                    "dibatalkan": dibatalkan,
                },
                level="ERROR",
            )
        alerted &= stale
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=check_interval_sec)
        except TimeoutError:
            continue
