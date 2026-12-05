import pytest

from smcbot.exchange.pairs import PairRegistry, parse_pair_info
from smcbot.exchange.pump import PumpDetector, sanitasi_summaries
from smcbot.settings.schema import ScannerSettings


def raw_pair(ticker_id, traded, maintenance=0, suspended=0, base="idr"):
    coin = traded.upper()
    return {
        "id": ticker_id.replace("_", ""),
        "symbol": f"{coin}IDR",
        "ticker_id": ticker_id,
        "base_currency": base,
        "traded_currency": traded,
        "traded_currency_unit": coin,
        "price_round": 8,
        "volume_precision": 8,
        "price_precision": 1,
        "quantity_increment": 0.00000001,
        "trade_min_base_currency": 10000,
        "trade_min_traded_currency": 0.0001,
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
            parse_pair_info(raw_pair("usdt_idr", "usdt")),
            parse_pair_info(raw_pair("eth_idr", "eth")),
            parse_pair_info(raw_pair("doge_idr", "doge")),
            parse_pair_info(raw_pair("rusak_idr", "rusak", maintenance=1)),
            parse_pair_info(raw_pair("mati_idr", "mati", suspended=1)),
        ]
    )


def tickers(**rows):
    return {
        pair: {"last": str(last), "vol_idr": str(vol)} for pair, (last, vol) in rows.items()
    }


def jalankan(detector, registry, now, row, **kwargs):
    return detector.scan(
        now=now,
        tickers=row,
        prices_24h=kwargs.pop("prices", {}),
        registry=registry,
        dipantau=kwargs.pop("dipantau", set()),
        terlindungi=kwargs.pop("terlindungi", set()),
    )


def isi(detector, registry, row, n=16):
    for i in range(n):
        jalankan(detector, registry, 1_000_000.0 + i * 60, row)


def test_tidak_ada_lagi_pemilihan_top_volume():
    with pytest.raises(ImportError):
        from smcbot.exchange.scanner import pilih_pair_otomatis  # noqa: F401


def test_scanner_tanpa_top_n():
    assert not hasattr(ScannerSettings(), "top_n")
    assert not hasattr(ScannerSettings(), "refresh_minutes")


def test_volume_idr_tidak_valid_dilewati():
    samples, _prices, dilewati = sanitasi_summaries(
        {
            "btc_idr": {"last": "100", "vol_idr": "1500"},
            "eth_idr": {"last": "100", "vol_idr": None},
            "doge_idr": {"last": "100"},
            "xrp_idr": {"last": "100", "vol_idr": "-5"},
        },
        {},
    )
    assert set(samples) == {"btc_idr"}
    assert samples["btc_idr"].vol_idr == 1500.0
    assert len(dilewati) == 3


def test_stablecoin_dikecualikan(registry):
    detector = PumpDetector(ScannerSettings(enabled=True, min_volume_idr_24h=0.0))
    naik = tickers(btc_idr=(100.0, 1e9), usdt_idr=(1.0, 1e9), eth_idr=(100.0, 1e9))
    lonjak = tickers(btc_idr=(120.0, 2e9), usdt_idr=(1.5, 2e9), eth_idr=(110.0, 2e9))
    isi(detector, registry, naik)
    hasil = jalankan(detector, registry, 1_000_000.0 + 16 * 60, lonjak)
    pairs = [m.pair for m in hasil.terdeteksi]
    assert "usdt_idr" not in pairs
    assert pairs == ["btc_idr", "eth_idr"]


def test_min_volume_disaring(registry):
    detector = PumpDetector(
        ScannerSettings(enabled=True, min_volume_idr_24h=1_000_000_000.0)
    )
    isi(detector, registry, tickers(btc_idr=(100.0, 500_000_000.0)))
    hasil = jalankan(
        detector, registry, 1_000_000.0 + 16 * 60, tickers(btc_idr=(120.0, 900_000_000.0))
    )
    assert hasil.terdeteksi == []


def test_maintenance_suspended_dan_tak_dikenal_dilewati(registry):
    detector = PumpDetector(ScannerSettings(enabled=True, min_volume_idr_24h=0.0))
    isi(
        detector,
        registry,
        tickers(rusak_idr=(100.0, 1e9), mati_idr=(100.0, 1e9), btc_idr=(100.0, 1e9)),
    )
    hasil = jalankan(
        detector,
        registry,
        1_000_000.0 + 16 * 60,
        tickers(
            rusak_idr=(120.0, 2e9),
            mati_idr=(120.0, 2e9),
            asing_idr=(120.0, 2e9),
            btc_idr=(120.0, 2e9),
        ),
    )
    assert [m.pair for m in hasil.terdeteksi] == ["btc_idr"]


def test_exclude_pairs_manual(registry):
    detector = PumpDetector(
        ScannerSettings(enabled=True, min_volume_idr_24h=0.0, exclude_pairs=["DOGE_IDR"])
    )
    isi(detector, registry, tickers(btc_idr=(100.0, 1e9), doge_idr=(100.0, 1e9)))
    hasil = jalankan(
        detector,
        registry,
        1_000_000.0 + 16 * 60,
        tickers(btc_idr=(120.0, 2e9), doge_idr=(120.0, 2e9)),
    )
    assert [m.pair for m in hasil.terdeteksi] == ["btc_idr"]


def test_jumlah_pair_idr_hanya_hitung_quote_idr():
    registry = PairRegistry.from_api(
        [
            raw_pair("btc_idr", "btc"),
            raw_pair("eth_idr", "eth"),
            raw_pair("btc_usdt", "btc", base="usdt"),
        ]
    )
    assert registry.jumlah_pair_idr() == 2


def test_jumlah_deteksi_tidak_dibatasi(registry):
    detector = PumpDetector(ScannerSettings(enabled=True, min_volume_idr_24h=0.0))
    daftar = [f"koin{i}_idr" for i in range(30)]
    reg = PairRegistry([parse_pair_info(raw_pair(p, p[:-4])) for p in daftar])
    awal = tickers(**{p: (100.0, 1e9) for p in daftar})
    akhir = tickers(**{p: (120.0, 2e9) for p in daftar})
    for i in range(16):
        jalankan(detector, reg, 1_000_000.0 + i * 60, awal)
    hasil = jalankan(detector, reg, 1_000_000.0 + 16 * 60, akhir)
    assert len(hasil.terdeteksi) == 30
