import math
from types import SimpleNamespace

from smcbot.settings.schema import EntrySettings, StopSettings
from smcbot.smc.model import (
    BEARISH,
    BOS,
    BULLISH,
    CHOCH,
    FairValueGap,
    OrderBlock,
    Pivot,
    SmcUpdate,
    StructureBreak,
    Trend,
    Zones,
)
from smcbot.strategy.model import Candle, CostContext
from smcbot.strategy.profiles import StrategyEngine

COST = CostContext(fee_buy_pct=0.2, fee_sell_pct=0.2, spread_pct=0.0)


def fake_engine(
    swing_bias=0,
    internal_bias=0,
    internal_low=90.0,
    swing_low=85.0,
    atr=2.0,
    internal_blocks=None,
    swing_blocks=None,
    fvg=None,
    closes=None,
):
    return SimpleNamespace(
        swing_trend=Trend(bias=swing_bias),
        internal_trend=Trend(bias=internal_bias),
        internal_low=Pivot(current_level=internal_low),
        swing_low=Pivot(current_level=swing_low),
        atr_value=atr,
        internal_order_blocks=internal_blocks or [],
        swing_order_blocks=swing_blocks or [],
        fvg_gaps=fvg or [],
        closes=closes or [100.0] * 200,
    )


def make_update(bar_index=100, breaks=(), new_iob=(), zones=None):
    update = SmcUpdate(bar_index=bar_index, bar_time=1000 + bar_index * 60)
    update.structure_breaks = list(breaks)
    update.new_internal_order_blocks = list(new_iob)
    update.zones = zones
    return update


def internal_bull_break(bar_index=100, tag=BOS):
    return StructureBreak("internal", BULLISH, tag, 99.0, 1000, bar_index - 5, bar_index)


def swing_bull_break(bar_index=100, tag=CHOCH):
    return StructureBreak("swing", BULLISH, tag, 99.0, 1000, bar_index - 50, bar_index)


def candle(close=100.0, open_=99.0, low=98.5, high=100.5, t=7000, volume=10.0):
    return Candle(t, open_, high, low, close, volume)


def test_structure_break_profile_internal_level():
    strategy = StrategyEngine(
        EntrySettings(profiles=["structure_break"], structure_level="internal"),
        StopSettings(atr_buffer_k=0.0),
    )
    engine = fake_engine()
    signal = strategy.on_bar(
        make_update(breaks=[internal_bull_break()]), candle(), engine, COST
    )
    assert signal is not None
    assert signal.profile == "structure_break"
    assert signal.stop_price == 90.0
    assert signal.r_distance == 10.0


def test_structure_break_level_swing_ignores_internal():
    strategy = StrategyEngine(
        EntrySettings(profiles=["structure_break"], structure_level="swing"),
        StopSettings(atr_buffer_k=0.0),
    )
    signal = strategy.on_bar(
        make_update(breaks=[internal_bull_break()]), candle(), fake_engine(), COST
    )
    assert signal is None


def test_bearish_break_never_triggers():
    strategy = StrategyEngine(
        EntrySettings(profiles=["structure_break"], structure_level="both"),
        StopSettings(atr_buffer_k=0.0),
    )
    bearish = StructureBreak("swing", BEARISH, CHOCH, 99.0, 1000, 50, 100)
    signal = strategy.on_bar(make_update(breaks=[bearish]), candle(), fake_engine(), COST)
    assert signal is None


def test_mtf_confirm_requires_swing_context():
    strategy = StrategyEngine(
        EntrySettings(profiles=["mtf_confirm"], mtf_confirm_choch_window=10),
        StopSettings(atr_buffer_k=0.0),
    )
    engine_bearish = fake_engine(swing_bias=BEARISH)
    signal = strategy.on_bar(
        make_update(breaks=[internal_bull_break()]), candle(), engine_bearish, COST
    )
    assert signal is None
    engine_bullish = fake_engine(swing_bias=BULLISH)
    signal = strategy.on_bar(
        make_update(bar_index=101, breaks=[internal_bull_break(101)]),
        candle(),
        engine_bullish,
        COST,
    )
    assert signal is not None
    assert signal.profile == "mtf_confirm"


def test_mtf_confirm_accepts_recent_swing_choch_window():
    strategy = StrategyEngine(
        EntrySettings(profiles=["mtf_confirm"], mtf_confirm_choch_window=10),
        StopSettings(atr_buffer_k=0.0),
    )
    engine = fake_engine(swing_bias=BEARISH)
    strategy.on_bar(make_update(bar_index=95, breaks=[swing_bull_break(95)]), candle(), engine, COST)
    signal = strategy.on_bar(
        make_update(bar_index=100, breaks=[internal_bull_break(100)]), candle(), engine, COST
    )
    assert signal is not None
    late = strategy.on_bar(
        make_update(bar_index=120, breaks=[internal_bull_break(120)]), candle(), engine, COST
    )
    assert late is None


def test_ob_retest_waits_for_touch_and_confirmation():
    strategy = StrategyEngine(
        EntrySettings(profiles=["ob_retest"]),
        StopSettings(atr_buffer_k=0.0),
    )
    engine = fake_engine()
    block = OrderBlock(97.0, 95.0, 5000, BULLISH)
    armed = strategy.on_bar(
        make_update(bar_index=100, breaks=[internal_bull_break(100)], new_iob=[block]),
        candle(),
        engine,
        COST,
    )
    assert armed is None
    no_touch = strategy.on_bar(
        make_update(bar_index=101), candle(low=98.0, close=100.0), engine, COST
    )
    assert no_touch is None
    bearish_touch = strategy.on_bar(
        make_update(bar_index=102),
        candle(low=96.5, close=96.6, open_=97.5),
        engine,
        COST,
    )
    assert bearish_touch is None
    signal = strategy.on_bar(
        make_update(bar_index=103),
        candle(low=96.5, close=98.0, open_=96.8),
        engine,
        COST,
    )
    assert signal is not None
    assert signal.profile == "ob_retest"
    assert signal.stop_price == 95.0


def test_filters_block_entry():
    entry = EntrySettings(
        profiles=["structure_break"],
        structure_level="internal",
        filters={
            "require_swing_trend_bullish": True,
            "require_discount_zone": True,
            "min_volume_quote": 10_000.0,
        },
    )
    strategy = StrategyEngine(entry, StopSettings(atr_buffer_k=0.0))
    engine = fake_engine(swing_bias=BULLISH)
    zones = Zones(120.0, 115.0, 108.0, 104.0, 101.0, 95.0)
    update = make_update(breaks=[internal_bull_break()], zones=zones)
    signal = strategy.on_bar(update, candle(close=100.0, volume=200.0), engine, COST)
    assert signal is not None
    engine_bear = fake_engine(swing_bias=BEARISH)
    update2 = make_update(breaks=[internal_bull_break()], zones=zones)
    assert strategy.on_bar(update2, candle(close=100.0, volume=200.0), engine_bear, COST) is None
    assert "filter_trend_swing" in strategy.last_rejections
    update3 = make_update(breaks=[internal_bull_break()], zones=zones)
    assert (
        strategy.on_bar(update3, candle(close=110.0, volume=200.0), engine, COST) is None
    )
    assert "filter_zona_discount" in strategy.last_rejections
    update4 = make_update(breaks=[internal_bull_break()], zones=zones)
    assert (
        strategy.on_bar(update4, candle(close=100.0, volume=0.5), engine, COST) is None
    )
    assert "filter_volume" in strategy.last_rejections


def test_fvg_filter():
    entry = EntrySettings(
        profiles=["structure_break"],
        structure_level="internal",
        filters={"require_unmitigated_fvg": True, "fvg_max_distance_pct": 1.0},
    )
    strategy = StrategyEngine(entry, StopSettings(atr_buffer_k=0.0))
    gap_near = FairValueGap(99.5, 98.5, BULLISH, 4000)
    engine = fake_engine(fvg=[gap_near])
    signal = strategy.on_bar(
        make_update(breaks=[internal_bull_break()]), candle(close=100.0), engine, COST
    )
    assert signal is not None
    gap_far = FairValueGap(90.0, 89.0, BULLISH, 4000)
    engine_far = fake_engine(fvg=[gap_far])
    assert (
        strategy.on_bar(
            make_update(breaks=[internal_bull_break()]), candle(close=100.0), engine_far, COST
        )
        is None
    )


def test_sl_too_tight_rejected():
    strategy = StrategyEngine(
        EntrySettings(profiles=["structure_break"], structure_level="internal"),
        StopSettings(atr_buffer_k=0.0),
    )
    engine = fake_engine(internal_low=99.9, swing_low=math.nan)
    signal = strategy.on_bar(
        make_update(breaks=[internal_bull_break()]), candle(close=100.0), engine, COST
    )
    assert signal is None
    assert "jarak_sl_di_bawah_biaya" in strategy.last_rejections
