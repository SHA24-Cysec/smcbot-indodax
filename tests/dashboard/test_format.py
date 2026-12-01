import pytest

from smcbot.dashboard.format import (
    bias_label,
    format_duration,
    format_idr,
    format_pct,
    format_price,
    sparkline_text,
    trade_rows_from_db,
)


def test_format_idr():
    assert format_idr(None) == "-"
    assert format_idr(1500000.0) == "Rp1.500.000"
    assert format_idr(-2500.0) == "Rp-2.500"


def test_format_price():
    assert format_price(None) == "-"
    assert format_price(1000000.0) == "1.000.000"
    assert format_price(0.00001234) == "1.234e-05"


def test_format_pct_and_duration():
    assert format_pct(1.5) == "+1.50%"
    assert format_pct(None) == "-"
    assert format_duration(45) == "45d"
    assert format_duration(125) == "2m05d"
    assert format_duration(7260) == "2j01m"
    assert format_duration(90000) == "1h01j"


def test_bias_label():
    assert bias_label(1) == "naik"
    assert bias_label(-1) == "turun"
    assert bias_label(0) == "netral"


def test_sparkline_text():
    assert sparkline_text([]) == ""
    flat = sparkline_text([5.0, 5.0, 5.0])
    assert len(flat) == 3 and len(set(flat)) == 1
    chart = sparkline_text([1.0, 2.0, 3.0, 4.0], width=4)
    assert len(chart) == 4
    assert chart[0] < chart[-1]


def test_trade_rows_from_db():
    rows = [
        {
            "pair": "btc_idr",
            "realized_pnl": 50000.0,
            "quantity": 0.5,
            "r_value": 100000.0,
            "opened_at_utc": "2026-11-30T00:00:00+00:00",
            "closed_at_utc": "2026-11-30T01:00:00+00:00",
        },
        {
            "pair": "eth_idr",
            "realized_pnl": None,
            "quantity": 1.0,
            "r_value": 0.0,
            "opened_at_utc": None,
            "closed_at_utc": None,
        },
    ]
    trades = trade_rows_from_db(rows)
    assert len(trades) == 1
    assert trades[0]["pnl"] == pytest.approx(50000.0)
    assert trades[0]["r_multiple"] == pytest.approx(1.0)
    assert trades[0]["duration_sec"] == pytest.approx(3600.0)


def test_format_log_minimal():
    from smcbot.dashboard.format import format_log_minimal

    waktu, pair, label, isi = format_log_minimal(
        {
            "ts_utc": "2026-11-30T10:02:11Z",
            "event_type": "ORDER_FILLED",
            "pair": "btc_idr",
            "payload": {"qty": 0.00042, "harga": 1498000000.0, "fee": 599.2},
        }
    )
    assert waktu == "17:02:11"
    assert pair == "btc_idr"
    assert label == "order terisi"
    assert "qty 0.00042" in isi
    assert "harga 1.498.000.000" in isi


def test_payload_ringkas_batasi_kunci_dan_lewati_struktur():
    from smcbot.dashboard.format import payload_ringkas

    isi = payload_ringkas({"a": 1, "b": {"x": 1}, "c": True, "d": "teks", "e": 5})
    assert isi == "a 1  c ya  d teks"


def test_label_event_tak_dikenal_pakai_fallback():
    from smcbot.dashboard.format import format_log_minimal

    _, _, label, _ = format_log_minimal({"event_type": "HAL_BARU", "payload": {}})
    assert label == "hal baru"


def test_cocok_filter_terhadap_tipe_mentah_dan_pair():
    from smcbot.dashboard.format import cocok_filter

    record = {"event_type": "API_ERROR", "pair": "btc_idr"}
    assert cocok_filter(record, "10:02 btc_idr gangguan API", "api_error")
    assert cocok_filter(record, "10:02 btc_idr gangguan API", "gangguan")
    assert cocok_filter(record, "10:02 btc_idr gangguan API", "btc")
    assert not cocok_filter(record, "10:02 btc_idr gangguan API", "doge")
    assert cocok_filter(record, "apa saja", "")


def test_waktu_wib_konversi():
    from smcbot.dashboard.format import waktu_wib

    assert waktu_wib("2026-11-30T10:02:11Z") == "17:02:11"
    assert waktu_wib("2026-11-30T20:30:00Z") == "03:30:00"
    assert waktu_wib("2026-11-30T05:00:00+00:00") == "12:00:00"
    assert waktu_wib("rusak") == "rusak"[11:19] or waktu_wib("rusak") == ""


def test_jam_wib_sekarang_dari_epoch():
    from smcbot.dashboard.format import jam_wib_sekarang

    assert jam_wib_sekarang(0.0) == "07:00:00"


def test_label_timeframe():
    from smcbot.dashboard.format import label_timeframe

    assert label_timeframe("15") == "15m"
    assert label_timeframe("60") == "60m"
    assert label_timeframe("1D") == "1D"
    assert label_timeframe(None) == "-"
