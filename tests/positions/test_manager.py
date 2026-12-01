import math

import pytest

from smcbot.positions.manager import Position, PositionTracker
from smcbot.settings.schema import ExitSettings, TrailingSettings


def make_tracker(
    entry=100.0,
    stop=95.0,
    trailing=None,
    exits=None,
    fee_buy=0.2,
    fee_sell=0.2,
):
    position = Position(
        position_id="p1",
        pair="btc_idr",
        entry_price=entry,
        quantity=1.0,
        stop_price=stop,
        initial_stop=stop,
        opened_at=1000,
        fee_buy_pct=fee_buy,
        fee_sell_pct=fee_sell,
    )
    return PositionTracker(
        position,
        trailing or TrailingSettings(),
        exits or ExitSettings(),
    )


def test_stop_hit_exits_at_stop_price():
    tracker = make_tracker()
    actions = tracker.on_price(94.0)
    assert len(actions) == 1
    assert actions[0].kind == "exit"
    assert actions[0].reason == "stop_loss"
    assert actions[0].price == 95.0
    assert tracker.closed


def test_activation_at_one_r_moves_to_breakeven_including_fees():
    tracker = make_tracker()
    assert tracker.activation_price == pytest.approx(105.0)
    actions = tracker.on_price(104.9)
    assert actions == []
    actions = tracker.on_price(105.0)
    kinds = [a.kind for a in actions]
    assert "trail_activated" in kinds
    assert "sl_moved" in kinds
    expected_breakeven = 100.0 * 1.002 / 0.998
    assert tracker.position.stop_price == pytest.approx(expected_breakeven)
    assert tracker.position.stop_price > 100.0


def test_custom_activation_r():
    tracker = make_tracker(trailing=TrailingSettings(activation_r=2.0))
    assert tracker.activation_price == pytest.approx(110.0)


def test_sl_never_moves_down():
    tracker = make_tracker(trailing=TrailingSettings(mode="structure"))
    tracker.on_price(106.0)
    sl_after_be = tracker.position.stop_price
    actions = tracker.on_bar_close(106.0, structure_low=90.0, atr=1.0)
    assert all(a.kind != "sl_moved" for a in actions)
    assert tracker.position.stop_price == sl_after_be


def test_structure_trailing_moves_up_only_below_close():
    tracker = make_tracker(trailing=TrailingSettings(mode="structure"))
    tracker.on_price(106.0)
    actions = tracker.on_bar_close(106.0, structure_low=103.0, atr=1.0)
    moved = [a for a in actions if a.kind == "sl_moved"]
    assert len(moved) == 1
    assert tracker.position.stop_price == 103.0
    actions = tracker.on_bar_close(104.0, structure_low=104.5, atr=1.0)
    assert all(a.kind != "sl_moved" for a in actions)
    assert tracker.position.stop_price == 103.0


def test_atr_trailing_uses_highest_close():
    tracker = make_tracker(trailing=TrailingSettings(mode="atr", atr_k=2.0))
    tracker.on_price(110.0)
    tracker.on_bar_close(110.0, structure_low=math.nan, atr=2.0)
    assert tracker.position.stop_price == pytest.approx(106.0)
    tracker.on_bar_close(108.0, structure_low=math.nan, atr=2.0)
    assert tracker.position.stop_price == pytest.approx(106.0)
    tracker.on_bar_close(112.0, structure_low=math.nan, atr=2.0)
    assert tracker.position.stop_price == pytest.approx(108.0)


def test_percent_trailing():
    tracker = make_tracker(trailing=TrailingSettings(mode="percent", percent=2.0))
    tracker.on_price(110.0)
    tracker.on_bar_close(110.0, structure_low=math.nan, atr=math.nan)
    assert tracker.position.stop_price == pytest.approx(107.8)


def test_no_trailing_before_activation():
    tracker = make_tracker(trailing=TrailingSettings(mode="atr", atr_k=1.0))
    tracker.on_bar_close(103.0, structure_low=math.nan, atr=1.0)
    assert tracker.position.stop_price == 95.0


def test_take_profit_exit():
    tracker = make_tracker(exits=ExitSettings(take_profit_r=2.0))
    assert tracker.take_profit_price == pytest.approx(110.0)
    actions = tracker.on_price(110.5)
    exit_actions = [a for a in actions if a.kind == "exit"]
    assert len(exit_actions) == 1
    assert exit_actions[0].reason == "take_profit"
    assert exit_actions[0].price == pytest.approx(110.0)


def test_time_stop_exit():
    tracker = make_tracker(exits=ExitSettings(time_stop_bars=3))
    assert tracker.on_bar_close(101.0, math.nan, math.nan) == []
    assert tracker.on_bar_close(101.0, math.nan, math.nan) == []
    actions = tracker.on_bar_close(101.0, math.nan, math.nan)
    assert actions[0].kind == "exit"
    assert actions[0].reason == "time_stop"


def test_bearish_choch_exit_only_when_enabled():
    from smcbot.smc.model import BEARISH, CHOCH, SmcUpdate, StructureBreak

    update = SmcUpdate(bar_index=10, bar_time=2000)
    update.structure_breaks = [
        StructureBreak("swing", BEARISH, CHOCH, 99.0, 1000, 5, 10)
    ]
    tracker_off = make_tracker()
    assert tracker_off.on_smc_update(update, 100.0) == []
    tracker_on = make_tracker(exits=ExitSettings(on_bearish_swing_choch=True))
    actions = tracker_on.on_smc_update(update, 100.0)
    assert actions[0].kind == "exit"
    assert actions[0].reason == "bearish_choch"
