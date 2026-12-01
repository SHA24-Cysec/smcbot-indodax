import math

import pytest

from smcbot.smc.model import TrailingExtremes
from smcbot.smc.volatility import AtrCalculator, CumulativeMeanRange
from smcbot.smc.zones import compute_zones, update_trailing


def test_zone_formulas_match_pine():
    trailing = TrailingExtremes(top=120.0, bottom=100.0)
    zones = compute_zones(trailing)
    assert zones.premium_top == 120.0
    assert zones.premium_bottom == pytest.approx(0.95 * 120 + 0.05 * 100)
    assert zones.equilibrium_top == pytest.approx(0.525 * 120 + 0.475 * 100)
    assert zones.equilibrium_bottom == pytest.approx(0.525 * 100 + 0.475 * 120)
    assert zones.discount_top == pytest.approx(0.95 * 100 + 0.05 * 120)
    assert zones.discount_bottom == 100.0


def test_zones_none_before_first_swing():
    assert compute_zones(TrailingExtremes()) is None


def test_trailing_nan_propagates_until_pivot_sets_it():
    trailing = TrailingExtremes()
    update_trailing(trailing, 110.0, 90.0, 1000)
    assert math.isnan(trailing.top)
    assert math.isnan(trailing.bottom)
    trailing.top = 105.0
    trailing.bottom = 95.0
    update_trailing(trailing, 110.0, 96.0, 2000)
    assert trailing.top == 110.0
    assert trailing.last_top_time == 2000
    assert trailing.bottom == 95.0
    assert trailing.last_bottom_time == 0


def test_atr_matches_manual_rma():
    atr = AtrCalculator(3)
    bars = [(10.0, 9.0, 9.5), (10.5, 9.5, 10.0), (11.0, 10.0, 10.8), (12.0, 10.5, 11.5)]
    values = [atr.update(h, low, c) for h, low, c in bars]
    tr = [1.0, 1.0, 1.0, 1.5]
    seed = sum(tr[:3]) / 3
    expected_last = (seed * 2 + tr[3]) / 3
    assert math.isnan(values[0])
    assert math.isnan(values[1])
    assert values[2] == pytest.approx(seed)
    assert values[3] == pytest.approx(expected_last)


def test_cumulative_mean_range_skips_first_bar():
    cmr = CumulativeMeanRange()
    first = cmr.update(10.0, 9.0, 9.5)
    assert math.isnan(first)
    second = cmr.update(10.5, 9.5, 10.0)
    assert second == pytest.approx(1.0)
    third = cmr.update(11.5, 10.2, 11.0)
    assert third == pytest.approx((1.0 + 1.5) / 2)
