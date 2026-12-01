import pytest

from smcbot.exchange.pairs import PairRegistry, parse_pair_info
from smcbot.exchange.scanner import pilih_pair_otomatis, volume_idr
from smcbot.settings.schema import ScannerSettings


def raw_pair(ticker_id, traded, maintenance=0, suspended=0, base="idr"):
    coin_upper = traded.upper()
    return {
        "id": ticker_id.replace("_", ""),
        "symbol": f"{coin_upper}IDR",
        "ticker_id": ticker_id,
        "base_currency": base,
        "traded_currency": traded,
        "traded_currency_unit": coin_upper,
        "price_round": 8,
        "volume_precision": 8,
        "price_precision": 1,
        "quantity_increment": 0.00000001,
        "trade_min_base_currency": 10000,
        "trade_min_traded_currency": 0.0001,
        "trade_fee_percent": 0.3,
        "trade_fee_percent_taker": 0.2,
        "trade_fee_percent_maker": 0.1,
        "is_maintenance": maintenance,
        "is_market_suspended": suspended,
    }


@pytest.fixture()
def registry():
    return PairRegistry(
        [
            parse_pair_info(raw_pair("btc_idr", "btc")),
            parse_pair_info(raw_pair("eth_idr", "eth")),
            parse_pair_info(raw_pair("usdt_idr", "usdt")),
            parse_pair_info(raw_pair("doge_idr", "doge")),
            parse_pair_info(raw_pair("rusak_idr", "rusak", maintenance=1)),
            parse_pair_info(raw_pair("mati_idr", "mati", suspended=1)),
        ]
    )


def tickers(**vols):
    return {pair: {"vol_idr": str(vol), "last": "1"} for pair, vol in vols.items()}


def scanner(**kwargs):
    base = {"enabled": True, "top_n": 10, "min_volume_idr_24h": 0.0}
    base.update(kwargs)
    return ScannerSettings(**base)


def test_volume_idr_parsing():
    assert volume_idr({"vol_idr": "1500"}) == 1500.0
    assert volume_idr({"vol_idr": None}) == 0.0
    assert volume_idr({}) == 0.0
    assert volume_idr({"vol_idr": "abc"}) == 0.0
    assert volume_idr({"vol_idr": "-5"}) == 0.0


def test_stablecoin_dikecualikan(registry):
    hasil = pilih_pair_otomatis(
        tickers(btc_idr=100, usdt_idr=99999, eth_idr=50), registry, scanner()
    )
    pairs = [p for p, _ in hasil]
    assert "usdt_idr" not in pairs
    assert pairs == ["btc_idr", "eth_idr"]


def test_urut_volume_dan_top_n(registry):
    hasil = pilih_pair_otomatis(
        tickers(btc_idr=10, eth_idr=30, doge_idr=20), registry, scanner(top_n=2)
    )
    assert [p for p, _ in hasil] == ["eth_idr", "doge_idr"]
    assert hasil[0][1] == 30.0


def test_min_volume_disaring(registry):
    hasil = pilih_pair_otomatis(
        tickers(btc_idr=5_000_000_000, doge_idr=100),
        registry,
        scanner(min_volume_idr_24h=1_000_000_000),
    )
    assert [p for p, _ in hasil] == ["btc_idr"]


def test_maintenance_suspended_dan_tak_dikenal_dilewati(registry):
    hasil = pilih_pair_otomatis(
        tickers(rusak_idr=100, mati_idr=100, asing_idr=100, btc_idr=1),
        registry,
        scanner(),
    )
    assert [p for p, _ in hasil] == ["btc_idr"]


def test_exclude_pairs_manual(registry):
    hasil = pilih_pair_otomatis(
        tickers(btc_idr=100, doge_idr=50),
        registry,
        scanner(exclude_pairs=["DOGE_IDR"]),
    )
    assert [p for p, _ in hasil] == ["btc_idr"]


def test_jumlah_pair_idr_hanya_hitung_quote_idr():
    registry = PairRegistry.from_api(
        [
            raw_pair("btc_idr", "btc"),
            raw_pair("eth_idr", "eth"),
            raw_pair("btc_usdt", "btc", base="usdt"),
        ]
    )
    assert registry.jumlah_pair_idr() == 2
