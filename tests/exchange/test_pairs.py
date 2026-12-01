import pytest

from smcbot.exchange.errors import ApiValidationError
from smcbot.exchange.pairs import PairRegistry, parse_pair_info

RAW_BTC = {
    "id": "btcidr",
    "symbol": "BTCIDR",
    "base_currency": "idr",
    "traded_currency": "btc",
    "traded_currency_unit": "BTC",
    "ticker_id": "btc_idr",
    "volume_precision": 0,
    "price_round": 8,
    "trade_min_base_currency": 10000,
    "is_maintenance": 0,
    "is_market_suspended": 0,
    "price_precision": 1000,
    "trade_min_traded_currency": 9.11e-06,
    "trade_fee_percent_taker": 0.2,
    "trade_fee_percent_maker": 0.1,
    "quantity_increment": 1e-08,
}


def make_registry() -> PairRegistry:
    return PairRegistry.from_api([RAW_BTC], {"btc_idr": 1000.0})


def test_parse_uses_increment_as_tick():
    info = parse_pair_info(RAW_BTC, 1000.0)
    assert info.price_tick == 1000.0
    assert info.quantity_increment == 1e-08


def test_unknown_pair_raises():
    registry = make_registry()
    with pytest.raises(ApiValidationError):
        registry.get("doge_idr")


def test_rounding_price_and_quantity():
    registry = make_registry()
    assert registry.round_price("btc_idr", 1094600123.0) == 1094600000.0
    assert registry.round_quantity("btc_idr", 0.000123456789) == pytest.approx(0.00012345)


def test_min_order_checks():
    registry = make_registry()
    with pytest.raises(ApiValidationError):
        registry.check_min_order("btc_idr", 1e-06, 1_000_000_000)
    with pytest.raises(ApiValidationError):
        registry.check_min_order("btc_idr", 1e-05, 100_000)
    registry.check_min_order("btc_idr", 1e-05, 1_100_000_000)


def test_suspended_pair_rejected():
    raw = dict(RAW_BTC)
    raw["is_market_suspended"] = 1
    registry = PairRegistry.from_api([raw], {"btc_idr": 1000.0})
    with pytest.raises(ApiValidationError):
        registry.validate_tradeable("btc_idr")


def test_incomplete_pair_data_rejected():
    raw = dict(RAW_BTC)
    del raw["quantity_increment"]
    with pytest.raises(ApiValidationError):
        parse_pair_info(raw)
