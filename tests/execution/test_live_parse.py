import pytest

from smcbot.execution.live import parse_order_fill
from smcbot.execution.model import STATUS_FILLED, OrderOutcome


def test_parse_buy_uses_order_rp():
    order = {"price": "1000000", "order_rp": "500000", "remain_rp": "100000"}
    filled, price = parse_order_fill(order, "buy", "btc", 900000.0)
    assert price == pytest.approx(1000000.0)
    assert filled == pytest.approx(400000.0 / 1000000.0)


def test_parse_buy_full_fill():
    order = {"price": "1000000", "order_rp": "500000", "remain_rp": "0"}
    filled, _ = parse_order_fill(order, "buy", "btc", 900000.0)
    assert filled == pytest.approx(0.5)


def test_parse_sell_uses_coin_fields():
    order = {"price": "1000000", "order_btc": "0.5", "remain_btc": "0.2"}
    filled, price = parse_order_fill(order, "sell", "btc", 900000.0)
    assert filled == pytest.approx(0.3)
    assert price == pytest.approx(1000000.0)


def test_parse_missing_fields_returns_zero():
    filled, price = parse_order_fill({}, "buy", "btc", 900000.0)
    assert filled == 0.0
    assert price == pytest.approx(900000.0)


def test_parse_price_fallback_when_zero():
    order = {"price": "0", "order_btc": "1", "remain_btc": "0"}
    filled, price = parse_order_fill(order, "sell", "btc", 850000.0)
    assert filled == pytest.approx(1.0)
    assert price == pytest.approx(850000.0)


def test_order_outcome_quote_amount():
    out = OrderOutcome(
        status=STATUS_FILLED,
        side="buy",
        client_order_id="cid",
        exchange_order_id="1",
        requested_qty=1.0,
        filled_qty=0.5,
        avg_price=200.0,
        fee_quote=0.2,
    )
    assert out.quote_amount == pytest.approx(100.0)
