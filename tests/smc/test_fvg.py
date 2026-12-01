from smcbot.smc.fvg import FvgTracker
from smcbot.smc.model import BEARISH, BULLISH


def run_chart(tracker, bars):
    opens, highs, lows, closes, times = [], [], [], [], []
    created_all, removed_all = [], []
    for i, (o, h, lo, c) in enumerate(bars):
        opens.append(o)
        highs.append(h)
        lows.append(lo)
        closes.append(c)
        times.append(1000 + i * 60)
        removed_all.extend(tracker.mitigate(h, lo))
        created_all.extend(tracker.detect(opens, highs, lows, closes, times, i))
    return created_all, removed_all


def test_bullish_fvg_detected_without_threshold():
    tracker = FvgTracker(auto_threshold=False)
    bars = [
        (10.0, 10.5, 9.8, 10.1),
        (10.1, 11.5, 10.0, 11.4),
        (11.6, 12.5, 11.0, 12.3),
    ]
    created, _ = run_chart(tracker, bars)
    assert len(created) == 1
    gap = created[0]
    assert gap.bias == BULLISH
    assert gap.top == 11.0
    assert gap.bottom == 10.5


def test_bearish_fvg_detected():
    tracker = FvgTracker(auto_threshold=False)
    bars = [
        (10.0, 10.2, 9.8, 10.0),
        (10.0, 10.1, 8.9, 9.0),
        (8.8, 9.5, 8.5, 8.7),
    ]
    created, _ = run_chart(tracker, bars)
    assert len(created) == 1
    assert created[0].bias == BEARISH
    assert created[0].top == 9.5
    assert created[0].bottom == 9.8


def test_fvg_mitigated_when_fully_filled():
    tracker = FvgTracker(auto_threshold=False)
    bars = [
        (10.0, 10.5, 9.8, 10.1),
        (10.1, 11.5, 10.0, 11.4),
        (11.6, 12.5, 11.0, 12.3),
        (12.3, 12.4, 10.6, 10.7),
        (10.7, 11.2, 10.3, 10.4),
    ]
    created, removed = run_chart(tracker, bars)
    assert len(created) == 1
    assert len(removed) == 1
    assert tracker.gaps == []


def test_auto_threshold_blocks_weak_gap_after_volatile_history():
    tracker = FvgTracker(auto_threshold=True)
    bars = [(10.0 + 0.5 * i, 11.0 + 0.5 * i, 9.5 + 0.5 * i, 10.8 + 0.5 * i) for i in range(5)]
    bars.append((13.0, 13.4, 12.9, 13.2))
    bars.append((13.5, 13.8, 13.45, 13.7))
    created, _ = run_chart(tracker, bars)
    assert created == []


def test_htf_fvg_uses_completed_buckets_only():
    tracker = FvgTracker(auto_threshold=False, timeframe_seconds=120)
    bars = [
        (10.0, 10.3, 9.9, 10.1),
        (10.1, 10.4, 10.0, 10.2),
        (10.2, 11.6, 10.15, 11.5),
        (11.5, 11.8, 11.3, 11.7),
        (12.0, 12.6, 11.9, 12.5),
        (12.5, 12.8, 12.2, 12.4),
        (12.4, 12.7, 12.3, 12.6),
    ]
    opens, highs, lows, closes, times = [], [], [], [], []
    created_all = []
    for i, (o, h, lo, c) in enumerate(bars):
        opens.append(o)
        highs.append(h)
        lows.append(lo)
        closes.append(c)
        times.append(1200 + i * 60)
        tracker.mitigate(h, lo)
        created_all.extend(tracker.detect(opens, highs, lows, closes, times, i))
    assert len(created_all) == 1
    gap = created_all[0]
    assert gap.bias == BULLISH
    assert gap.top == 11.9
    assert gap.bottom == 10.4
