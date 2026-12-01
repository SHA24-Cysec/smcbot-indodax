import pytest

from smcbot.smc.engine import SmcEngine
from smcbot.smc.levels import PeriodLevelTracker

DAY = 86400


def test_daily_levels_use_previous_completed_day():
    tracker = PeriodLevelTracker("D", tz_offset_hours=0)
    base = 1_700_000_000 - (1_700_000_000 % DAY)
    assert tracker.update(10.0, 9.0, base) is None
    assert tracker.update(12.0, 9.5, base + 3600) is None
    levels = tracker.update(11.0, 10.0, base + DAY)
    assert levels.high == 12.0
    assert levels.low == 9.0
    levels2 = tracker.update(15.0, 8.0, base + DAY + 3600)
    assert levels2.high == 12.0
    levels3 = tracker.update(9.0, 7.0, base + 2 * DAY)
    assert levels3.high == 15.0
    assert levels3.low == 8.0


def test_weekly_bucket_changes_on_monday():
    tracker = PeriodLevelTracker("W", tz_offset_hours=0)
    sunday = 1_700_956_800
    monday = sunday + DAY
    assert tracker.update(10.0, 9.0, sunday) is None
    levels = tracker.update(11.0, 10.0, monday)
    assert levels is not None
    assert levels.high == 10.0


def test_invalid_period_rejected():
    with pytest.raises(ValueError):
        PeriodLevelTracker("H")


def test_engine_exposes_levels_when_enabled():
    engine = SmcEngine(
        swing_length=3,
        internal_length=2,
        eq_bars=2,
        atr_length=3,
        mtf_levels_enabled=True,
        levels_tz_offset_hours=0,
    )
    base = 1_700_000_000 - (1_700_000_000 % DAY)
    engine.process_bar(base, 10.0, 11.0, 9.0, 10.5)
    update = engine.process_bar(base + DAY, 10.5, 11.5, 10.0, 11.0)
    assert update.levels is not None
    assert update.levels["D"].high == 11.0
    assert update.levels["D"].low == 9.0


def test_engine_rejects_bad_bars():
    engine = SmcEngine(swing_length=3, internal_length=2, eq_bars=2, atr_length=3)
    engine.process_bar(1000, 10.0, 11.0, 9.0, 10.5)
    with pytest.raises(ValueError):
        engine.process_bar(1000, 10.0, 11.0, 9.0, 10.5)
    with pytest.raises(ValueError):
        engine.process_bar(2000, 10.0, 9.0, 11.0, 10.5)
    with pytest.raises(ValueError):
        engine.process_bar(3000, float("nan"), 11.0, 9.0, 10.5)
