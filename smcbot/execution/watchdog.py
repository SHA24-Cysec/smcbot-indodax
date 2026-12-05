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
    kill_switch=None,
) -> None:
    alerted: set[str] = set()
    while not stop_event.is_set():
        stale = heartbeat.stale(stale_after_sec)
        if stale and kill_switch is not None:
            kill_switch.pause_entries()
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
    known_client_ids: set[str] | None = None,
    strict: bool = False,
) -> int:
    try:
        result = await private_client.open_orders()
    except Exception as exc:
        logger.log(
            "API_ERROR",
            {"deadman": f"gagal_baca_open_orders: {exc}"},
            level="WARNING",
        )
        if strict:
            raise RuntimeError("deadman open orders unknown") from exc
        return 0
    if not isinstance(result, dict) or not isinstance(result.get("orders"), list):
        if strict:
            raise RuntimeError("deadman malformed open orders")
        return 0
    orders = result["orders"]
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
        if known_client_ids is not None and client_order_id not in known_client_ids:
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
    kill_switch=None,
    repository=None,
) -> None:
    alerted: set[str] = set()
    while not stop_event.is_set():
        stale = set(heartbeat.stale(stale_after_sec))
        for name in sorted(stale):
            if kill_switch is not None:
                kill_switch.pause_entries()
            known = None if repository is None else {
                attempt["client_order_id"] for root in repository.fetch_pending_orders()
                for attempt in repository.fetch_attempts(root["client_order_id"])
            }
            try:
                dibatalkan = await cancel_bot_orders(
                    private_client, logger, pairs=[name], known_client_ids=known, strict=True
                )
            except Exception:
                logger.log("DEADMAN", {"pair": name, "status": "unknown_retry"}, level="ERROR")
                continue
            alerted.add(name)
            logger.log(
                "DEADMAN",
                {
                    "aksi": "cancel_order_worker_macet",
                    "pair": name,
                    "cancel_requests": dibatalkan,
                    "status": "unconfirmed_reconcile_required",
                },
                level="ERROR",
            )
        alerted &= stale
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=check_interval_sec)
        except TimeoutError:
            continue
