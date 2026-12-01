from smcbot.smc.engine import SmcEngine
from smcbot.smc.leg import LegDetector


def feed(engine, bars):
    updates = []
    for i, (o, h, lo, c) in enumerate(bars):
        updates.append(engine.process_bar(1000 + i * 60, o, h, lo, c))
    return updates


def bar(price, spread=1.0):
    return (price, price + spread, price - spread, price)


def test_leg_detects_pivot_high_after_size_bars():
    detector = LegDetector(3)
    highs = [10.0, 11.0, 15.0, 12.0, 11.5, 11.0, 10.5]
    lows = [9.0, 10.0, 14.0, 11.0, 10.5, 10.0, 9.5]
    results = [detector.update(highs[: i + 1], lows[: i + 1], i) for i in range(len(highs))]
    assert results[3] == (False, True)
    assert results[5] == (True, False)
    assert all(r == (False, False) for i, r in enumerate(results) if i not in (3, 5))


def test_leg_detects_pivot_low():
    detector = LegDetector(3)
    highs = [11.0, 10.5, 7.0, 10.0, 10.5, 11.0, 11.5]
    lows = [10.0, 9.5, 5.0, 9.0, 9.5, 10.0, 10.5]
    results = [detector.update(highs[: i + 1], lows[: i + 1], i) for i in range(len(highs))]
    assert results[5] == (False, True)


def test_engine_swing_pivot_level_and_lag():
    engine = SmcEngine(swing_length=3, internal_length=2, eq_bars=2, atr_length=5)
    bars = [bar(10), bar(11), bar(15, 2.0), bar(12), bar(11.5), bar(11), bar(10.5)]
    feed(engine, bars)
    assert engine.swing_high.current_level == 17.0
    assert engine.swing_high.bar_index == 2
    assert engine.swing_high.crossed is False


def test_pivot_not_confirmed_before_lag():
    engine = SmcEngine(swing_length=3, internal_length=2, eq_bars=2, atr_length=5)
    bars = [bar(10), bar(11), bar(15, 2.0), bar(12), bar(11.5)]
    feed(engine, bars)
    import math

    assert math.isnan(engine.swing_high.current_level)
