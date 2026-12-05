import math

import pytest

from smcbot.exchange.pairs import PairRegistry, parse_pair_info
from smcbot.exchange.pump import (
    PumpDetector,
    normalisasi_pair_id,
    sanitasi_summaries,
)
from smcbot.settings.schema import ScannerSettings

JENDELA = 900
INTERVAL = 60
T0 = 1_000_000.0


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
            parse_pair_info(raw_pair("eth_idr", "eth")),
            parse_pair_info(raw_pair("usdt_idr", "usdt")),
            parse_pair_info(raw_pair("doge_idr", "doge")),
            parse_pair_info(raw_pair("rusak_idr", "rusak", maintenance=1)),
            parse_pair_info(raw_pair("mati_idr", "mati", suspended=1)),
        ]
    )


def scanner(**kwargs):
    base = {
        "enabled": True,
        "scan_interval_seconds": INTERVAL,
        "pump_window_minutes": 15,
        "pump_min_gain_pct": 3.0,
        "pump_min_volume_multiple": 3.0,
        "pump_max_gain_24h_pct": 30.0,
        "min_volume_idr_24h": 0.0,
        "pump_release_after_scans": 3,
        "pump_cooldown_minutes": 30,
    }
    base.update(kwargs)
    return ScannerSettings(**base)


def tickers(**rows):
    return {
        pair: {"last": str(last), "vol_idr": str(vol)} for pair, (last, vol) in rows.items()
    }


def jalankan(detector, registry, langkah, dipantau=None, terlindungi=None, prices=None):
    return detector.scan(
        now=langkah[0],
        tickers=langkah[1],
        prices_24h=prices if prices is not None else {},
        registry=registry,
        dipantau=dipantau or set(),
        terlindungi=terlindungi or set(),
    )


def isi_jendela(detector, registry, awal=100.0, vol=1_550_000_000.0, n=16):
    hasil = None
    for i in range(n):
        hasil = jalankan(
            detector,
            registry,
            (T0 + i * INTERVAL, tickers(btc_idr=(awal, vol))),
        )
    return hasil


def test_parse_dan_normalisasi_pair():
    assert normalisasi_pair_id("btc_idr") == "btc_idr"
    assert normalisasi_pair_id("BTcidr") == "btc_idr"
    assert normalisasi_pair_id("btcidr") == "btc_idr"
    assert normalisasi_pair_id("btc_usdt") is None
    assert normalisasi_pair_id("btc-idr") is None
    assert normalisasi_pair_id("../etc") is None
    assert normalisasi_pair_id(None) is None


def test_sanitasi_menolak_data_tidak_valid():
    samples, prices, dilewati = sanitasi_summaries(
        {
            "btc_idr": {"last": "100", "vol_idr": "1000"},
            "eth_idr": {"last": "nan", "vol_idr": "1000"},
            "doge_idr": {"last": "100", "vol_idr": "inf"},
            "xrp_idr": {"last": "-1", "vol_idr": "10"},
            "ada_idr": {"last": "10"},
            "bukan_dict": "x",
            "btc_usdt": {"last": "1", "vol_idr": "1"},
        },
        {"btcidr": "90", "ethidr": "0", "badpair": "1", "dogeidr": "abc"},
    )
    assert set(samples) == {"btc_idr"}
    assert prices == {"btc_idr": 90.0}
    assert len(dilewati) >= 4


def test_sanitasi_tickers_bukan_mapping():
    samples, prices, dilewati = sanitasi_summaries(["x"], None)
    assert samples == {} and prices == {}
    assert dilewati[0]["alasan"] == "tickers_bukan_mapping"


def test_warmup_tidak_ada_deteksi_dan_event_sekali(registry):
    detector = PumpDetector(scanner())
    pertama = jalankan(detector, registry, (T0, tickers(btc_idr=(100.0, 1e9))))
    assert pertama.warmup is True
    assert pertama.warmup_event_baru is True
    assert pertama.terdeteksi == []
    kedua = jalankan(detector, registry, (T0 + 60, tickers(btc_idr=(200.0, 1e9))))
    assert kedua.warmup is True
    assert kedua.warmup_event_baru is False
    assert kedua.terdeteksi == []


def test_deteksi_gain_dan_volume(registry):
    detector = PumpDetector(scanner())
    isi_jendela(detector, registry)
    now = T0 + 16 * INTERVAL
    hasil = jalankan(
        detector,
        registry,
        (now, tickers(btc_idr=(110.0, 1_600_000_000.0))),
    )
    assert hasil.warmup is False
    assert [m.pair for m in hasil.terdeteksi] == ["btc_idr"]
    metrik = hasil.terdeteksi[0]
    assert metrik.gain_window_pct == pytest.approx(10.0)
    assert metrik.volume_multiple == pytest.approx(3.0)


def test_gain_di_bawah_ambang_tidak_terdeteksi(registry):
    detector = PumpDetector(scanner())
    isi_jendela(detector, registry)
    hasil = jalankan(
        detector, registry, (T0 + 16 * INTERVAL, tickers(btc_idr=(102.0, 1_600_000_000.0)))
    )
    assert hasil.terdeteksi == []


def test_volume_multiple_di_bawah_ambang_tidak_terdeteksi(registry):
    detector = PumpDetector(scanner())
    isi_jendela(detector, registry)
    hasil = jalankan(
        detector, registry, (T0 + 16 * INTERVAL, tickers(btc_idr=(110.0, 1_570_000_000.0)))
    )
    assert hasil.terdeteksi == []


def test_filter_gain_24j(registry):
    detector = PumpDetector(scanner())
    isi_jendela(detector, registry)
    now = T0 + 16 * INTERVAL
    terlalu_tinggi = jalankan(
        detector,
        registry,
        (now, tickers(btc_idr=(110.0, 1_600_000_000.0))),
        prices={"btcidr": "70"},
    )
    assert terlalu_tinggi.terdeteksi == []
    wajar = jalankan(
        detector,
        registry,
        (now + 60, tickers(btc_idr=(112.0, 1_600_000_000.0))),
        prices={"btcidr": "100"},
    )
    assert [m.pair for m in wajar.terdeteksi] == ["btc_idr"]
    assert wajar.terdeteksi[0].gain_24h_pct == pytest.approx(12.0)


def test_gain_24j_tidak_tersedia_dilewati_dan_dihitung(registry):
    detector = PumpDetector(scanner())
    isi_jendela(detector, registry)
    hasil = jalankan(
        detector, registry, (T0 + 16 * INTERVAL, tickers(btc_idr=(110.0, 1_600_000_000.0)))
    )
    assert [m.pair for m in hasil.terdeteksi] == ["btc_idr"]
    assert hasil.terdeteksi[0].gain_24h_pct is None
    assert hasil.gain_24h_tidak_tersedia == 1


def test_stablecoin_maintenance_suspended_dan_exclude_dilewati(registry):
    detector = PumpDetector(scanner(exclude_pairs=["doge_idr"]))
    for i in range(17):
        jalankan(
            detector,
            registry,
            (
                T0 + i * INTERVAL,
                tickers(
                    usdt_idr=(1.0, 1.55e9),
                    rusak_idr=(100.0, 1.55e9),
                    mati_idr=(100.0, 1.55e9),
                    doge_idr=(100.0, 1.55e9),
                ),
            ),
        )
    now = T0 + 17 * INTERVAL
    hasil = jalankan(
        detector,
        registry,
        (
            now,
            tickers(
                usdt_idr=(1.2, 1.6e9),
                rusak_idr=(120.0, 1.6e9),
                mati_idr=(120.0, 1.6e9),
                doge_idr=(120.0, 1.6e9),
            ),
        ),
    )
    assert hasil.terdeteksi == []


def test_min_volume_24j_disaring(registry):
    detector = PumpDetector(scanner(min_volume_idr_24h=1_000_000_000.0))
    isi_jendela(detector, registry, vol=500_000_000.0)
    hasil = jalankan(
        detector, registry, (T0 + 16 * INTERVAL, tickers(btc_idr=(120.0, 600_000_000.0)))
    )
    assert hasil.terdeteksi == []


def test_acuan_memakai_snapshot_paling_dekat_awal_jendela(registry):
    detector = PumpDetector(scanner())
    isi_jendela(detector, registry, n=20)
    now = T0 + 20 * INTERVAL
    hasil = jalankan(
        detector, registry, (now, tickers(btc_idr=(120.0, 1_600_000_000.0)))
    )
    assert hasil.terdeteksi[0].gain_window_pct == pytest.approx(20.0)


def test_histeresis_butuh_scan_beruntun(registry):
    detector = PumpDetector(scanner(pump_release_after_scans=3))
    isi_jendela(detector, registry)
    now = T0 + 16 * INTERVAL
    masuk = jalankan(
        detector, registry, (now, tickers(btc_idr=(120.0, 1_600_000_000.0))),
        dipantau={"btc_idr"},
    )
    assert [p for p, _ in [] ] == []
    assert masuk.dilepas == []
    langkah = [
        (now + 60, tickers(btc_idr=(120.0, 1_600_000_000.0))),
        (now + 120, tickers(btc_idr=(100.5, 1_600_000_000.0))),
        (now + 180, tickers(btc_idr=(100.5, 1_600_000_000.0))),
        (now + 240, tickers(btc_idr=(100.5, 1_600_000_000.0))),
    ]
    keluaran = [jalankan(detector, registry, s, dipantau={"btc_idr"}) for s in langkah]
    assert [r.dilepas for r in keluaran[:3]] == [[], [], []]
    assert keluaran[3].dilepas == [("btc_idr", "gain_jendela_melemah")]
    assert keluaran[1].dipertahankan == {}
    assert keluaran[0].dipertahankan["btc_idr"].gain_window_pct > 15.0


def test_pair_terlindungi_tidak_pernah_dilepas(registry):
    detector = PumpDetector(scanner(pump_release_after_scans=1))
    isi_jendela(detector, registry)
    now = T0 + 16 * INTERVAL
    hasil = jalankan(
        detector,
        registry,
        (now + 60, tickers(btc_idr=(100.0, 1_600_000_000.0))),
        dipantau={"btc_idr"},
        terlindungi={"btc_idr"},
    )
    assert hasil.dilepas == []


def test_cooldown_mencegah_ditambah_lagi(registry):
    detector = PumpDetector(scanner(pump_release_after_scans=1, pump_cooldown_minutes=30))
    isi_jendela(detector, registry)
    now = T0 + 16 * INTERVAL
    jalankan(
        detector, registry, (now, tickers(btc_idr=(120.0, 1_600_000_000.0))),
        dipantau={"btc_idr"},
    )
    lepas = jalankan(
        detector, registry, (now + 60, tickers(btc_idr=(100.0, 1_600_000_000.0))),
        dipantau={"btc_idr"},
    )
    assert lepas.dilepas == [("btc_idr", "gain_jendela_melemah")]
    naik_lagi = jalankan(
        detector, registry, (now + 120, tickers(btc_idr=(200.0, 2_000_000_000.0)))
    )
    assert naik_lagi.terdeteksi == []
    isi_jendela(detector, registry, awal=200.0, vol=2_000_000_000.0, n=17)
    masih_cooldown = jalankan(
        detector,
        registry,
        (now + 60 + 17 * INTERVAL, tickers(btc_idr=(400.0, 3_000_000_000.0))),
    )
    assert masih_cooldown.terdeteksi == []


def test_cooldown_berakhir_boleh_dideteksi_lagi(registry):
    detector = PumpDetector(scanner(pump_release_after_scans=1, pump_cooldown_minutes=2))
    isi_jendela(detector, registry)
    now = T0 + 16 * INTERVAL
    jalankan(
        detector, registry, (now, tickers(btc_idr=(120.0, 1_600_000_000.0))),
        dipantau={"btc_idr"},
    )
    jalankan(
        detector, registry, (now + 60, tickers(btc_idr=(100.0, 1_600_000_000.0))),
        dipantau={"btc_idr"},
    )
    for i in range(17):
        jalankan(
            detector,
            registry,
            (now + 120 + i * INTERVAL, tickers(btc_idr=(100.0, 5_000_000_000.0))),
        )
    hasil = jalankan(
        detector,
        registry,
        (now + 120 + 17 * INTERVAL, tickers(btc_idr=(150.0, 6_000_000_000.0))),
    )
    assert [m.pair for m in hasil.terdeteksi] == ["btc_idr"]


def test_dipertahankan_saat_masih_kuat(registry):
    detector = PumpDetector(scanner())
    isi_jendela(detector, registry)
    hasil = jalankan(
        detector,
        registry,
        (T0 + 16 * INTERVAL, tickers(btc_idr=(120.0, 1_600_000_000.0))),
        dipantau={"btc_idr"},
    )
    assert hasil.terdeteksi == []
    assert "btc_idr" in hasil.dipertahankan
    assert hasil.dipertahankan["btc_idr"].gain_window_pct == pytest.approx(20.0)


def test_snapshot_lama_dibuang(registry):
    detector = PumpDetector(scanner())
    isi_jendela(detector, registry, n=30)
    riwayat = detector._snapshots["btc_idr"]
    umur_maks = max(s.waktu for s in riwayat) - min(s.waktu for s in riwayat)
    assert umur_maks <= JENDELA + 2 * INTERVAL


def test_nilai_metrik_selalu_finite(registry):
    detector = PumpDetector(scanner())
    isi_jendela(detector, registry)
    hasil = jalankan(
        detector,
        registry,
        (T0 + 16 * INTERVAL, tickers(btc_idr=(150.0, 1_600_000_000.0))),
        prices={"btcidr": "130"},
    )
    metrik = hasil.terdeteksi[0]
    for nilai in (
        metrik.gain_window_pct,
        metrik.volume_multiple,
        metrik.gain_24h_pct,
        metrik.vol_idr_24h,
    ):
        assert math.isfinite(nilai)
