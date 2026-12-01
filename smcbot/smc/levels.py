import math
from datetime import UTC, datetime, timedelta

from smcbot.smc.model import PeriodLevels

PERIODS = ("D", "W", "M")


class PeriodLevelTracker:
    def __init__(self, period: str, tz_offset_hours: int = 7):
        if period not in PERIODS:
            raise ValueError(f"period tidak dikenal: {period}")
        self._period = period
        self._offset = timedelta(hours=tz_offset_hours)
        self._bucket: tuple | None = None
        self._high = math.nan
        self._low = math.nan
        self._high_time = 0
        self._low_time = 0
        self._prev: PeriodLevels | None = None

    def _bucket_key(self, bar_time: int) -> tuple:
        local = datetime.fromtimestamp(bar_time, tz=UTC) + self._offset
        if self._period == "D":
            return (local.year, local.month, local.day)
        if self._period == "W":
            iso = local.isocalendar()
            return (iso[0], iso[1])
        return (local.year, local.month)

    def update(self, high: float, low: float, bar_time: int) -> PeriodLevels | None:
        key = self._bucket_key(bar_time)
        if self._bucket is None:
            self._bucket = key
        elif key != self._bucket:
            self._prev = PeriodLevels(self._high, self._low, self._high_time, self._low_time)
            self._bucket = key
            self._high = math.nan
            self._low = math.nan
        if math.isnan(self._high) or high > self._high:
            self._high = high
            self._high_time = bar_time
        if math.isnan(self._low) or low < self._low:
            self._low = low
            self._low_time = bar_time
        return self._prev
