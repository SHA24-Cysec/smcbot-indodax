from smcbot.scheduler.loop import CandleCloseDetector


def rows(times):
    return [
        {"time": t, "open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "volume": 1.0}
        for t in times
    ]


def test_detector_skips_open_bar():
    det = CandleCloseDetector(900)
    now = 10_000
    out = det.extract_closed(rows([8100, 9000, 9900]), now)
    assert [r["time"] for r in out] == [8100, 9000]


def test_detector_never_repeats_bars():
    det = CandleCloseDetector(900)
    first = det.extract_closed(rows([900, 1800]), 10_000)
    assert len(first) == 2
    again = det.extract_closed(rows([900, 1800, 2700]), 10_000)
    assert [r["time"] for r in again] == [2700]
    assert det.extract_closed(rows([900, 1800, 2700]), 10_000) == []


def test_detector_ignores_out_of_order_old_bars():
    det = CandleCloseDetector(900)
    det.extract_closed(rows([1800]), 10_000)
    assert det.extract_closed(rows([900]), 10_000) == []
