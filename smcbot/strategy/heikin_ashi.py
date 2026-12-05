from dataclasses import dataclass
from typing import Literal

ModeHeikinAshi = Literal["bullish", "strong"]


@dataclass(frozen=True)
class BarHeikinAshi:
    time: int
    open: float
    high: float
    low: float
    close: float

    @property
    def bullish(self) -> bool:
        return self.close > self.open

    @property
    def strong(self) -> bool:
        return self.bullish and self.low >= self.open


class HeikinAshiTracker:
    """Pelacak candle Heikin Ashi dari candle asli, tanpa I/O.

    Hanya dipakai sebagai konfirmasi entry; candle HA tidak pernah menggantikan
    candle asli. Waktu yang tidak lebih besar dari waktu terakhir diabaikan agar
    pemrosesan ulang candle yang sama (rollback detector) idempoten.
    """

    def __init__(self) -> None:
        self._last_time: int | None = None
        self._last: BarHeikinAshi | None = None
        self._prev_open: float | None = None
        self._prev_close: float | None = None
        self._streak_bullish = 0
        self._streak_strong = 0

    @property
    def last(self) -> BarHeikinAshi | None:
        return self._last

    def observe(
        self, time: int, open: float, high: float, low: float, close: float
    ) -> BarHeikinAshi | None:
        if self._last_time is not None and time <= self._last_time:
            return None
        if self._prev_open is None or self._prev_close is None:
            ha_open = (open + close) / 2
        else:
            ha_open = (self._prev_open + self._prev_close) / 2
        ha_close = (open + high + low + close) / 4
        ha_high = max(high, ha_open, ha_close)
        ha_low = min(low, ha_open, ha_close)
        bar = BarHeikinAshi(time=time, open=ha_open, high=ha_high, low=ha_low, close=ha_close)
        self._streak_bullish = self._streak_bullish + 1 if bar.bullish else 0
        self._streak_strong = self._streak_strong + 1 if bar.strong else 0
        self._prev_open = ha_open
        self._prev_close = ha_close
        self._last_time = time
        self._last = bar
        return bar

    def streak(self, mode: ModeHeikinAshi) -> int:
        if mode == "bullish":
            return self._streak_bullish
        if mode == "strong":
            return self._streak_strong
        raise ValueError(f"mode heikin ashi tidak dikenal: {mode}")
