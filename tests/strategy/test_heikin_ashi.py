import math

import pytest

from smcbot.strategy.heikin_ashi import BarHeikinAshi, HeikinAshiTracker

BAR = [
    (60, 10.0, 14.0, 8.0, 12.0),
    (120, 12.0, 18.0, 11.0, 16.0),
    (180, 16.0, 20.0, 11.0, 19.0),
    (240, 19.0, 19.5, 17.0, 17.5),
    (300, 17.5, 18.0, 15.0, 16.0),
    (360, 16.0, 17.0, 13.0, 13.5),
]


def jalankan(bars) -> HeikinAshiTracker:
    tracker = HeikinAshiTracker()
    for t, o, h, lo, c in bars:
        tracker.observe(t, o, h, lo, c)
    return tracker


def snapshot(tracker: HeikinAshiTracker):
    last = tracker.last
    assert last is not None
    return (
        last.time,
        last.open,
        last.high,
        last.low,
        last.close,
        tracker.streak("bullish"),
        tracker.streak("strong"),
    )


def test_rumus_manual_nilai_hitung_tangan():
    tracker = jalankan(BAR[:1])
    bar = tracker.last
    assert bar == BarHeikinAshi(time=60, open=11.0, high=14.0, low=8.0, close=11.0)
    assert bar.bullish is False
    assert bar.strong is False

    tracker.observe(*BAR[1])
    bar = tracker.last
    assert bar.open == 11.0
    assert bar.close == 14.25
    assert bar.high == 18.0
    assert bar.low == 11.0
    assert bar.bullish is True
    assert bar.strong is True

    tracker.observe(*BAR[2])
    bar = tracker.last
    assert bar.open == 12.625
    assert bar.close == 16.5
    assert bar.high == 20.0
    assert bar.low == 11.0
    assert bar.bullish is True
    assert bar.strong is False


def test_seed_bar_pertama_pakai_rerata_open_close():
    tracker = HeikinAshiTracker()
    assert tracker.last is None
    assert tracker.streak("bullish") == 0
    assert tracker.streak("strong") == 0
    bar = tracker.observe(60, 10.0, 14.0, 8.0, 12.0)
    assert bar is not None
    assert bar.open == (10.0 + 12.0) / 2
    assert bar.close == (10.0 + 14.0 + 8.0 + 12.0) / 4


def test_tiada_lookahead_output_prefiks_identik():
    penuh = HeikinAshiTracker()
    seluruh = []
    for row in BAR:
        penuh.observe(*row)
        seluruh.append(snapshot(penuh))
    for k in range(1, len(BAR) + 1):
        prefiks = jalankan(BAR[:k])
        assert snapshot(prefiks) == seluruh[k - 1]


def test_idempoten_berdasarkan_time():
    tracker = jalankan(BAR[:3])
    sebelum = snapshot(tracker)
    assert tracker.observe(*BAR[1]) is None
    assert snapshot(tracker) == sebelum
    assert tracker.observe(180, 16.0, 20.0, 13.0, 19.0) is None
    assert snapshot(tracker) == sebelum
    bar = tracker.observe(240, 19.0, 19.5, 17.0, 17.5)
    assert bar is not None
    assert snapshot(tracker)[0] == 240


def test_time_mundur_diabaikan():
    tracker = jalankan(BAR[:3])
    sebelum = snapshot(tracker)
    assert tracker.observe(120, 12.0, 18.0, 11.0, 16.0) is None
    assert snapshot(tracker) == sebelum


def test_streak_bullish_dan_strong():
    tracker = jalankan(BAR[:2])
    assert tracker.streak("bullish") == 1
    assert tracker.streak("strong") == 1
    tracker.observe(*BAR[2])
    assert tracker.streak("bullish") == 2
    assert tracker.streak("strong") == 0
    tracker.observe(*BAR[3])
    assert tracker.streak("bullish") == 3
    assert tracker.streak("strong") == 1
    tracker.observe(*BAR[4])
    assert tracker.streak("bullish") == 4
    assert tracker.streak("strong") == 0


def test_streak_reset_oleh_candle_bearish():
    tracker = jalankan(BAR)
    assert tracker.last is not None
    assert tracker.last.bullish is False
    assert tracker.streak("bullish") == 0
    assert tracker.streak("strong") == 0


def test_ha_close_sama_dengan_ha_open_bukan_bullish():
    tracker = HeikinAshiTracker()
    bar = tracker.observe(60, 10.0, 14.0, 8.0, 12.0)
    assert bar is not None
    assert bar.close == bar.open
    assert bar.bullish is False
    assert bar.strong is False
    assert tracker.streak("bullish") == 0


def test_strong_wajib_tanpa_lower_wick_ha():
    tracker = HeikinAshiTracker()
    bar = tracker.observe(60, 10.0, 14.0, 8.0, 12.0)
    assert bar is not None and not bar.strong
    bar = tracker.observe(120, 12.0, 18.0, 11.0, 16.0)
    assert bar is not None and bar.strong
    bar = tracker.observe(180, 16.0, 20.0, 11.0, 19.0)
    assert bar is not None and bar.bullish and not bar.strong
    assert bar.low < bar.open


def test_high_low_ha_mencakup_open_close():
    tracker = HeikinAshiTracker()
    for row in BAR:
        bar = tracker.observe(*row)
        assert bar is not None
        assert bar.high >= max(bar.open, bar.close, row[2])
        assert bar.low <= min(bar.open, bar.close, row[3])


def test_mode_tidak_valid_ditolak():
    tracker = HeikinAshiTracker()
    with pytest.raises(ValueError):
        tracker.streak("netral")


def test_harga_ekstrem_tetap_finite():
    tracker = HeikinAshiTracker()
    bar = tracker.observe(60, 1e12, 1e12 + 5.0, 1e12 - 5.0, 1e12 + 1.0)
    assert bar is not None
    for nilai in (bar.open, bar.high, bar.low, bar.close):
        assert math.isfinite(nilai)
