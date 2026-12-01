from smcbot.smc.engine import SmcEngine
from smcbot.smc.model import BEARISH, BOS, BULLISH, CHOCH
from smcbot.smc.structure import confluence_bars


def make_engine(**kwargs):
    defaults = dict(swing_length=3, internal_length=2, eq_bars=2, atr_length=5)
    defaults.update(kwargs)
    return SmcEngine(**defaults)


def feed_ohlc(engine, rows):
    updates = []
    for i, (o, h, lo, c) in enumerate(rows):
        updates.append(engine.process_bar(1000 + i * 60, o, h, lo, c))
    return updates


RALLY_BREAK = [
    (10.0, 11.0, 9.0, 10.0),
    (10.0, 11.0, 9.5, 10.5),
    (10.5, 14.0, 10.0, 13.0),
    (13.0, 13.5, 11.0, 11.5),
    (11.5, 12.0, 10.8, 11.0),
    (11.0, 11.5, 10.5, 10.8),
    (10.8, 11.2, 10.4, 10.9),
    (10.9, 13.0, 10.8, 12.9),
    (12.9, 15.0, 12.8, 14.8),
]


def test_first_swing_break_is_bos_then_bias_bullish():
    engine = make_engine()
    updates = feed_ohlc(engine, RALLY_BREAK)
    swing_breaks = [
        b
        for u in updates
        for b in u.structure_breaks
        if b.scope == "swing" and b.direction == BULLISH
    ]
    assert len(swing_breaks) == 1
    assert swing_breaks[0].tag == BOS
    assert swing_breaks[0].level == 14.0
    assert engine.swing_trend.bias == BULLISH
    assert engine.swing_high.crossed is True


def test_crossed_flag_prevents_duplicate_break():
    engine = make_engine()
    rows = RALLY_BREAK + [(14.8, 16.0, 14.5, 15.5), (15.5, 16.5, 15.0, 16.0)]
    updates = feed_ohlc(engine, rows)
    swing_bullish = [
        b
        for u in updates
        for b in u.structure_breaks
        if b.scope == "swing" and b.direction == BULLISH
    ]
    assert len(swing_bullish) == 1


def test_bearish_break_after_bullish_is_choch():
    engine = make_engine()
    rows = RALLY_BREAK + [
        (14.8, 15.2, 13.0, 13.2),
        (13.2, 13.4, 12.0, 12.2),
        (12.2, 12.4, 11.0, 11.2),
        (11.2, 11.4, 10.0, 10.2),
        (10.2, 10.4, 8.0, 8.2),
    ]
    updates = feed_ohlc(engine, rows)
    swing_bearish = [
        b
        for u in updates
        for b in u.structure_breaks
        if b.scope == "swing" and b.direction == BEARISH
    ]
    assert len(swing_bearish) == 1
    assert swing_bearish[0].tag == CHOCH
    assert engine.swing_trend.bias == BEARISH


def test_internal_break_suppressed_when_equal_to_swing_level():
    engine = make_engine(internal_length=3)
    updates = feed_ohlc(engine, RALLY_BREAK)
    internal_bullish = [
        b
        for u in updates
        for b in u.structure_breaks
        if b.scope == "internal" and b.direction == BULLISH
    ]
    assert internal_bullish == []


def test_confluence_strict_vs_corrected():
    o, h, lo, c = 10.0, 10.7, 9.0, 9.5
    strict_bull, strict_bear = confluence_bars(o, h, lo, c, True, True)
    fixed_bull, fixed_bear = confluence_bars(o, h, lo, c, True, False)
    assert (strict_bull, strict_bear) == (False, True)
    assert (fixed_bull, fixed_bear) == (True, False)


def test_confluence_disabled_always_true():
    assert confluence_bars(1.0, 2.0, 0.5, 1.5, False, True) == (True, True)
