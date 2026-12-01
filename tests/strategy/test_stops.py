import math

from smcbot.strategy.model import CostContext
from smcbot.strategy.stops import compute_initial_stop, validate_stop

COST = CostContext(fee_buy_pct=0.2, fee_sell_pct=0.2, spread_pct=0.1)


def test_stop_from_order_block_with_atr_buffer():
    stop, source = compute_initial_stop(100.0, "order_block", 95.0, 93.0, 90.0, 2.0, 0.5)
    assert stop == 94.0
    assert source == "order_block"


def test_stop_falls_back_to_internal_then_swing():
    stop, source = compute_initial_stop(100.0, "order_block", None, 93.0, 90.0, 2.0, 0.0)
    assert (stop, source) == (93.0, "internal_low")
    stop, source = compute_initial_stop(100.0, "order_block", None, math.nan, 90.0, 2.0, 0.0)
    assert (stop, source) == (90.0, "swing_low")


def test_stop_structure_source_ignores_ob():
    stop, source = compute_initial_stop(100.0, "structure", 95.0, 93.0, 90.0, 2.0, 0.0)
    assert (stop, source) == (93.0, "internal_low")


def test_stop_rejected_without_base_or_atr():
    stop, reason = compute_initial_stop(100.0, "order_block", None, math.nan, math.nan, 2.0, 0.5)
    assert stop is None
    assert reason == "tanpa_level_dasar"
    stop, reason = compute_initial_stop(100.0, "order_block", 95.0, 93.0, 90.0, math.nan, 0.5)
    assert stop is None
    assert reason == "atr_belum_siap"


def test_validate_stop_rejects_too_tight_and_too_wide():
    ok, reason = validate_stop(100.0, 99.9, COST, None)
    assert not ok
    assert reason == "jarak_sl_di_bawah_biaya"
    ok, reason = validate_stop(100.0, 90.0, COST, 5.0)
    assert not ok
    assert reason == "jarak_sl_melebihi_batas"
    ok, reason = validate_stop(100.0, 97.0, COST, 5.0)
    assert ok


def test_validate_stop_rejects_inverted():
    ok, reason = validate_stop(100.0, 101.0, COST, None)
    assert not ok
    assert reason == "stop_di_atas_entry"
