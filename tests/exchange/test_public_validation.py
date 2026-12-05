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


class _Respon:
    def __init__(self, payload):
        self.status_code = 200
        self._payload = payload
        self.text = ""

    def json(self):
        return self._payload


def _klien(payload):
    from smcbot.exchange.public import PublicClient

    client = PublicClient()
    client._client = type(
        "Palsu",
        (),
        {
            "get": staticmethod(lambda *a, **k: _menunggu(_Respon(payload))),
            "aclose": staticmethod(lambda: _menunggu(None)),
        },
    )()
    return client


async def _menunggu(nilai):
    return nilai


def test_summaries_lengkap_memvalidasi_prices_24h():
    import asyncio

    payload = {
        "tickers": {"btc_idr": {"last": "100", "vol_idr": "1000"}},
        "prices_24h": {"btcidr": "90", "ethidr": "nan", "xrpidr": "0", "usd": 5},
        "prices_7d": {"btcidr": "80"},
    }
    client = _klien(payload)
    tickers, prices = asyncio.run(client.summaries_lengkap())
    assert tickers == payload["tickers"]
    assert prices == {"btcidr": 90.0}


def test_summaries_lama_tetap_mengembalikan_tickers():
    import asyncio

    payload = {"tickers": {"btc_idr": {"last": "1", "vol_idr": "2"}}, "prices_24h": {}}
    tickers = asyncio.run(_klien(payload).summaries())
    assert tickers == payload["tickers"]


def test_summaries_tanpa_prices_24h_tidak_gagal():
    import asyncio

    payload = {"tickers": {"btc_idr": {"last": "1", "vol_idr": "2"}}}
    tickers, prices = asyncio.run(_klien(payload).summaries_lengkap())
    assert tickers and prices == {}


def test_summaries_bentuk_tidak_dikenal_ditolak():
    import asyncio

    with pytest.raises(ApiValidationError):
        asyncio.run(_klien({"tickers": []}).summaries_lengkap())
