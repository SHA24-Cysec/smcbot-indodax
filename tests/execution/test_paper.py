import asyncio

import pytest

from smcbot.exchange.pairs import PairInfo
from smcbot.execution.model import STATUS_FILLED, STATUS_REJECTED
from smcbot.execution.paper import PaperExecution, vwap_for_quantity
from smcbot.settings.schema import PaperSettings


def make_info() -> PairInfo:
    return PairInfo(
        id="btcidr",
        symbol="BTCIDR",
        ticker_id="btc_idr",
        base_currency="idr",
        traded_currency="btc",
        traded_currency_unit="BTC",
        price_round=8,
        volume_precision=8,
        price_tick=1000.0,
        quantity_increment=1e-8,
        trade_min_base_currency=10000.0,
        trade_min_traded_currency=1e-8,
        trade_fee_percent_maker=0.1,
        trade_fee_percent_taker=0.2,
        is_maintenance=False,
        is_market_suspended=False,
    )


class FakePublic:
    def __init__(self, sell_levels, buy_levels, ticker_data=None):
        self.sell_levels = sell_levels
        self.buy_levels = buy_levels
        self.ticker_data = ticker_data or {}

    async def depth(self, pair_id):
        return {"sell": self.sell_levels, "buy": self.buy_levels}

    async def ticker(self, pair_id):
        return self.ticker_data


def settings():
    return PaperSettings(
        initial_balance_idr=10_000_000.0,
        fee_pct_taker=0.2,
        fee_pct_maker=0.1,
        slippage_pct=0.0,
    )


def test_vwap_for_quantity():
    levels = [(100.0, 1.0), (110.0, 1.0)]
    assert vwap_for_quantity(levels, 1.5) == pytest.approx((100.0 + 55.0) / 1.5)
    assert vwap_for_quantity(levels, 5.0) is None


def test_buy_fills_from_depth_with_fee():
    public = FakePublic([["1000000", "1.0"]], [["990000", "1.0"]])
    ex = PaperExecution(public, settings())
    out = asyncio.run(ex.buy(make_info(), 0.5, 1000000.0, "cid-1"))
    assert out.status == STATUS_FILLED
    assert out.avg_price == pytest.approx(1000000.0)
    assert out.fee_quote == pytest.approx(500000.0 * 0.002)
    assert ex.balance_idr == pytest.approx(10_000_000.0 - 500000.0 - 1000.0)
    assert ex.coin_balance("btc") == pytest.approx(0.5)


def test_buy_rejected_when_balance_low():
    public = FakePublic([["1000000", "100.0"]], [])
    ex = PaperExecution(public, settings(), balance_idr=1000.0)
    out = asyncio.run(ex.buy(make_info(), 1.0, 1000000.0, "cid-2"))
    assert out.status == STATUS_REJECTED
    assert out.reason == "saldo_idr_kurang"
    assert ex.balance_idr == 1000.0


def test_sell_rejected_without_coin():
    public = FakePublic([], [["1000000", "1.0"]])
    ex = PaperExecution(public, settings())
    out = asyncio.run(ex.sell(make_info(), 0.1, 1000000.0, "cid-3"))
    assert out.status == STATUS_REJECTED
    assert out.reason == "saldo_koin_kurang"


def test_round_trip_updates_balances():
    public = FakePublic([["1000000", "1.0"]], [["1000000", "1.0"]])
    ex = PaperExecution(public, settings())
    asyncio.run(ex.buy(make_info(), 0.2, 1000000.0, "cid-4"))
    out = asyncio.run(ex.sell(make_info(), 0.2, 1000000.0, "cid-5"))
    assert out.status == STATUS_FILLED
    assert ex.coin_balance("btc") == pytest.approx(0.0)
    assert ex.balance_idr == pytest.approx(10_000_000.0 - 2 * 200000.0 * 0.002)


def test_slippage_applied():
    public = FakePublic([["1000000", "1.0"]], [])
    cfg = PaperSettings(
        initial_balance_idr=10_000_000.0,
        fee_pct_taker=0.0,
        fee_pct_maker=0.0,
        slippage_pct=1.0,
    )
    ex = PaperExecution(public, cfg)
    out = asyncio.run(ex.buy(make_info(), 0.1, 1000000.0, "cid-6"))
    assert out.avg_price == pytest.approx(1010000.0)


def test_buy_falls_back_to_ticker_when_depth_thin():
    public = FakePublic(
        [["1000000", "0.01"]],
        [],
        ticker_data={"sell": "1005000", "last": "1000000"},
    )
    ex = PaperExecution(public, settings())
    out = asyncio.run(ex.buy(make_info(), 1.0, 1000000.0, "cid-7"))
    assert out.status == STATUS_FILLED
    assert out.avg_price == pytest.approx(1005000.0)
