import pytest

from smcbot.risk.sizing import (
    SizingRejected,
    compute_position_size,
    floor_to_increment,
)


def test_basic_sizing_formula():
    result = compute_position_size(
        equity=10_000_000,
        risk_pct=1.0,
        entry_price=1_000_000,
        stop_price=950_000,
        balance_quote=10_000_000,
        qty_increment=1e-8,
        min_qty=1e-6,
        min_quote=10_000,
        fee_buy_pct=0.2,
    )
    assert result.quantity == pytest.approx(100_000 / 50_000)
    assert result.effective_risk_pct == pytest.approx(1.0, rel=1e-6)
    assert result.capped_by_balance is False


def test_sizing_capped_by_balance_records_lower_risk():
    result = compute_position_size(
        equity=10_000_000,
        risk_pct=50.0,
        entry_price=1_000_000,
        stop_price=990_000,
        balance_quote=2_000_000,
        qty_increment=1e-8,
        min_qty=1e-6,
        min_quote=10_000,
        fee_buy_pct=0.2,
    )
    assert result.capped_by_balance is True
    assert result.quote_cost <= 2_000_000 * (1 + 1e-9)
    assert result.effective_risk_pct < 50.0


def test_sizing_rounds_down_to_increment():
    result = compute_position_size(
        equity=1_000_000,
        risk_pct=1.0,
        entry_price=150_000,
        stop_price=140_000,
        balance_quote=1_000_000,
        qty_increment=0.01,
        min_qty=0.01,
        min_quote=10_000,
        fee_buy_pct=0.2,
    )
    assert result.quantity == pytest.approx(1.0)
    assert (result.quantity / 0.01) % 1 == pytest.approx(0.0, abs=1e-9)


def test_sizing_rejects_below_minimums():
    with pytest.raises(SizingRejected) as exc:
        compute_position_size(
            equity=100_000,
            risk_pct=0.1,
            entry_price=1_000_000,
            stop_price=900_000,
            balance_quote=100_000,
            qty_increment=1e-8,
            min_qty=1e-2,
            min_quote=10_000,
            fee_buy_pct=0.2,
        )
    assert exc.value.reason == "di_bawah_minimum_koin"
    with pytest.raises(SizingRejected) as exc:
        compute_position_size(
            equity=100_000,
            risk_pct=0.1,
            entry_price=1_000_000,
            stop_price=900_000,
            balance_quote=100_000,
            qty_increment=1e-8,
            min_qty=1e-4,
            min_quote=10_000,
            fee_buy_pct=0.2,
        )
    assert exc.value.reason == "di_bawah_minimum_idr"


def test_sizing_rejects_invalid_inputs():
    with pytest.raises(SizingRejected):
        compute_position_size(0, 1, 100, 90, 100, 0.01, 0.01, 10, 0.2)
    with pytest.raises(SizingRejected):
        compute_position_size(100, 0, 100, 90, 100, 0.01, 0.01, 10, 0.2)
    with pytest.raises(SizingRejected):
        compute_position_size(100, 1, 100, 110, 100, 0.01, 0.01, 10, 0.2)


def test_floor_to_increment_handles_float_noise():
    assert floor_to_increment(0.3, 0.1) == pytest.approx(0.3)
    assert floor_to_increment(1.0000000001, 0.01) == pytest.approx(1.0)
    with pytest.raises(ValueError):
        floor_to_increment(1.0, 0)
