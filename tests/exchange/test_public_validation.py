import pytest

from smcbot.exchange.errors import ApiValidationError
from smcbot.exchange.public import validate_candles


def make_candle(t, o=10.0, h=12.0, lo=9.0, c=11.0, v=1.0):
    return {"Time": t, "Open": o, "High": h, "Low": lo, "Close": c, "Volume": v}


def test_valid_candles_pass():
    out = validate_candles([make_candle(100), make_candle(200)])
    assert out[0]["time"] == 100
    assert out[1]["close"] == 11.0


def test_nan_rejected():
    with pytest.raises(ApiValidationError):
        validate_candles([make_candle(100, o=float("nan"))])


def test_missing_field_rejected():
    bad = make_candle(100)
    del bad["Close"]
    with pytest.raises(ApiValidationError):
        validate_candles([bad])


def test_low_above_high_rejected():
    with pytest.raises(ApiValidationError):
        validate_candles([make_candle(100, h=9.0, lo=12.0)])


def test_non_increasing_time_rejected():
    with pytest.raises(ApiValidationError):
        validate_candles([make_candle(200), make_candle(100)])


def test_string_volume_accepted():
    out = validate_candles([make_candle(100, v="0.25375575")])
    assert out[0]["volume"] == pytest.approx(0.25375575)
