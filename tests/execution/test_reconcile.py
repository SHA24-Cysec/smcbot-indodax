import asyncio

from smcbot.execution.reconcile import reconcile_startup


class FakePrivate:
    def __init__(self, balances, orders_by_pair):
        self.balances = balances
        self.orders_by_pair = orders_by_pair

    async def get_info(self):
        return {"balance": self.balances}

    async def open_orders(self, pair=None):
        return {"orders": self.orders_by_pair.get(pair, [])}


class FakeRepo:
    def __init__(self, open_positions):
        self.open_positions = open_positions
        self.closed = []

    def fetch_open_positions(self):
        return self.open_positions

    def close_position(self, position_id, close_reason, realized_pnl):
        self.closed.append((position_id, close_reason))


class FakeLogger:
    def __init__(self):
        self.records = []

    def log(self, event_type, payload=None, level="INFO", pair=None, position_id=None):
        self.records.append((event_type, payload, level))
        return {}


def test_reconcile_adopts_when_balance_matches():
    private = FakePrivate({"idr": "500000", "btc": "0.5"}, {})
    repo = FakeRepo([{"position_id": "p1", "pair": "btc_idr", "quantity": 0.5}])
    logger = FakeLogger()
    report = asyncio.run(reconcile_startup(private, repo, logger, ["btc_idr"]))
    assert report["positions_adopted"] == ["p1"]
    assert report["positions_closed_externally"] == []
    assert report["balance_idr"] == 500000.0
    assert repo.closed == []


def test_reconcile_closes_position_sold_externally():
    private = FakePrivate({"idr": "0", "btc": "0.01"}, {})
    repo = FakeRepo([{"position_id": "p2", "pair": "btc_idr", "quantity": 0.5}])
    logger = FakeLogger()
    report = asyncio.run(reconcile_startup(private, repo, logger, ["btc_idr"]))
    assert report["positions_closed_externally"] == ["p2"]
    assert repo.closed == [("p2", "reconcile_saldo_kurang")]
    assert logger.records[-1][2] == "WARNING"


def test_reconcile_reports_stray_orders():
    private = FakePrivate(
        {"idr": "100000"},
        {"btc_idr": [{"order_id": 99, "client_order_id": "x", "type": "buy"}]},
    )
    repo = FakeRepo([])
    logger = FakeLogger()
    report = asyncio.run(reconcile_startup(private, repo, logger, ["btc_idr"]))
    assert report["open_orders"] == 1
    assert report["stray_orders"][0]["order_id"] == "99"
