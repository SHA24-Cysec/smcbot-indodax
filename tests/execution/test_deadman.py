import asyncio
import time

from smcbot.exchange.errors import ApiResponseError
from smcbot.execution.watchdog import Heartbeat, cancel_bot_orders, deadman_loop

ORDER_BTC = {
    "order_id": "6423",
    "client_order_id": "smc-abc",
    "type": "sell",
    "symbol": "BTCIDR",
}
ORDER_ETH = {
    "order_id": "7001",
    "client_order_id": "smx-def",
    "type": "buy",
    "symbol": "ETHIDR",
}
ORDER_MANUAL = {
    "order_id": "7002",
    "client_order_id": "manual-1",
    "type": "buy",
    "symbol": "BTCIDR",
}


class FakePrivate:
    def __init__(self, orders, fail_open=False, fail_cancel=False):
        self.orders = orders
        self.fail_open = fail_open
        self.fail_cancel = fail_cancel
        self.cancelled = []

    async def open_orders(self, pair=None):
        if self.fail_open:
            raise ApiResponseError("bursa sibuk")
        return {"orders": self.orders}

    async def cancel_order(self, pair, order_id, side):
        if self.fail_cancel:
            raise ApiResponseError("gagal batal")
        self.cancelled.append((pair, order_id, side))
        return {}


class FakeLogger:
    def __init__(self):
        self.entries = []

    def log(self, event, data, level="INFO", pair=None):
        self.entries.append((event, data, level))


def test_cancel_bot_orders_hanya_order_bot_dan_pair_terpilih():
    private = FakePrivate([ORDER_BTC, ORDER_ETH, ORDER_MANUAL])
    logger = FakeLogger()
    dibatalkan = asyncio.run(cancel_bot_orders(private, logger, pairs=["btc_idr"]))
    assert dibatalkan == 1
    assert private.cancelled == [("BTCIDR", 6423, "sell")]


def test_cancel_bot_orders_tanpa_filter_mencakup_semua_pair():
    private = FakePrivate([ORDER_BTC, ORDER_ETH, ORDER_MANUAL])
    dibatalkan = asyncio.run(cancel_bot_orders(private, FakeLogger()))
    assert dibatalkan == 2
    assert ("BTCIDR", 6423, "sell") in private.cancelled
    assert ("ETHIDR", 7001, "buy") in private.cancelled


def test_cancel_bot_orders_gagal_baca_kembali_nol():
    private = FakePrivate([], fail_open=True)
    logger = FakeLogger()
    assert asyncio.run(cancel_bot_orders(private, logger)) == 0
    assert any(event == "API_ERROR" for event, _, _ in logger.entries)


def test_cancel_bot_orders_gagal_batal_tetap_mencoba_order_lain():
    private = FakePrivate([ORDER_BTC, ORDER_ETH], fail_cancel=True)
    logger = FakeLogger()
    assert asyncio.run(cancel_bot_orders(private, logger)) == 0
    assert private.cancelled == []
    assert sum(1 for event, _, _ in logger.entries if event == "API_ERROR") == 2


def test_deadman_loop_membatalkan_order_pair_yang_macet():
    heartbeat = Heartbeat()
    heartbeat.beat("btc_idr", now=time.monotonic() - 500.0)
    private = FakePrivate([ORDER_BTC, ORDER_MANUAL])
    logger = FakeLogger()
    stop = asyncio.Event()

    async def jalan():
        task = asyncio.create_task(
            deadman_loop(private, heartbeat, 60.0, 0.01, logger, stop)
        )
        await asyncio.sleep(0.05)
        stop.set()
        await task

    asyncio.run(jalan())
    assert private.cancelled == [("BTCIDR", 6423, "sell")]
    assert any(event == "DEADMAN" for event, _, _ in logger.entries)


def test_deadman_loop_tidak_membatalkan_saat_heartbeat_segar():
    heartbeat = Heartbeat()
    heartbeat.beat("btc_idr")
    private = FakePrivate([ORDER_BTC])
    logger = FakeLogger()
    stop = asyncio.Event()

    async def jalan():
        task = asyncio.create_task(
            deadman_loop(private, heartbeat, 60.0, 0.01, logger, stop)
        )
        await asyncio.sleep(0.05)
        stop.set()
        await task

    asyncio.run(jalan())
    assert private.cancelled == []
    assert not any(event == "DEADMAN" for event, _, _ in logger.entries)
