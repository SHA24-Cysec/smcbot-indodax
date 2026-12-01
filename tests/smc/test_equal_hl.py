import math

import pytest

from smcbot.smc.engine import SmcEngine
from smcbot.smc.equal_hl import is_equal_level


def test_is_equal_level_threshold():
    assert is_equal_level(100.0, 100.4, 0.1, 5.0) is True
    assert is_equal_level(100.0, 100.6, 0.1, 5.0) is False
    assert is_equal_level(math.nan, 100.0, 0.1, 5.0) is False
    assert is_equal_level(100.0, 100.4, 0.1, math.nan) is False


def test_engine_emits_eqh_for_double_top():
    engine = SmcEngine(swing_length=10, internal_length=4, eq_bars=2, atr_length=3)
    prices = [
        10.0, 10.2, 10.4, 10.6, 12.0, 10.6, 10.4, 10.2,
        10.4, 10.6, 12.01, 10.6, 10.4, 10.2, 10.0, 9.8,
    ]
    events = []
    for i, p in enumerate(prices):
        update = engine.process_bar(1000 + i * 60, p, p + 0.3, p - 0.3, p)
        events.extend(update.equal_levels)
    eqh = [e for e in events if e.kind == "eqh"]
    assert len(eqh) == 1
    assert eqh[0].first_level == pytest.approx(12.3)
    assert eqh[0].second_level == pytest.approx(12.31)
