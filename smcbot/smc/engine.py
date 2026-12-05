import math

from smcbot.smc.equal_hl import is_equal_level
from smcbot.smc.fvg import FvgTracker
from smcbot.smc.history import HistoryWindow
from smcbot.smc.leg import LegDetector
from smcbot.smc.levels import PERIODS, PeriodLevelTracker
from smcbot.smc.model import (
    BEARISH,
    BOS,
    BULLISH,
    CHOCH,
    SCOPE_INTERNAL,
    SCOPE_SWING,
    EqualLevelEvent,
    Pivot,
    SmcUpdate,
    StructureBreak,
    TrailingExtremes,
    Trend,
)
from smcbot.smc.order_block import mitigate_order_blocks, store_order_block
from smcbot.smc.structure import confluence_bars, crossed_over, crossed_under
from smcbot.smc.volatility import AtrCalculator, CumulativeMeanRange
from smcbot.smc.zones import compute_zones, update_trailing


class SmcEngine:
    def __init__(
        self,
        swing_length: int = 50,
        internal_length: int = 5,
        eq_bars: int = 3,
        eq_threshold: float = 0.1,
        ob_volatility_source: str = "atr",
        ob_mitigation: str = "close",
        max_order_blocks: int = 100,
        confluence_filter: bool = False,
        strict_parity: bool = True,
        fvg_enabled: bool = False,
        fvg_auto_threshold: bool = True,
        fvg_timeframe_seconds: int | None = None,
        mtf_levels_enabled: bool = False,
        levels_tz_offset_hours: int = 7,
        atr_length: int = 200,
        history_limit: int = 10000,
        max_fvg_gaps: int = 1000,
        chart_timeframe_seconds: int | None = None,
    ):
        if ob_volatility_source not in ("atr", "range"):
            raise ValueError("ob_volatility_source harus atr atau range")
        if ob_mitigation not in ("close", "highlow"):
            raise ValueError("ob_mitigation harus close atau highlow")
        if max_order_blocks < 1:
            raise ValueError("max_order_blocks minimal 1")
        if eq_threshold < 0:
            raise ValueError("eq_threshold tidak boleh negatif")
        if history_limit < max(swing_length + 1, internal_length + 1, eq_bars + 1, 3):
            raise ValueError("history_limit di bawah lookback pivot")
        if chart_timeframe_seconds is not None:
            if type(chart_timeframe_seconds) is not int or chart_timeframe_seconds < 60:
                raise ValueError("chart timeframe minimal 60 detik")
            if fvg_timeframe_seconds is not None:
                if (fvg_timeframe_seconds < chart_timeframe_seconds
                        or fvg_timeframe_seconds % chart_timeframe_seconds != 0):
                    raise ValueError("FVG timeframe harus >= chart dan kelipatan utuh chart")
                if fvg_timeframe_seconds == chart_timeframe_seconds:
                    fvg_timeframe_seconds = None
        if max_fvg_gaps < 1:
            raise ValueError("max_fvg_gaps minimal 1")
        self.history_limit = history_limit
        self.max_fvg_gaps = max_fvg_gaps
        self.active_internal_order_blocks = []
        self.active_swing_order_blocks = []
        self.active_fvg_gaps = []
        self.swing_length = swing_length
        self.internal_length = internal_length
        self.eq_bars = eq_bars
        self.eq_threshold = eq_threshold
        self.ob_volatility_source = ob_volatility_source
        self.ob_mitigation = ob_mitigation
        self.max_order_blocks = max_order_blocks
        self.confluence_filter = confluence_filter
        self.strict_parity = strict_parity
        self._swing_leg = LegDetector(swing_length)
        self._internal_leg = LegDetector(internal_length)
        self._equal_leg = LegDetector(eq_bars)
        self.opens = HistoryWindow(history_limit)
        self.highs = HistoryWindow(history_limit)
        self.lows = HistoryWindow(history_limit)
        self.closes = HistoryWindow(history_limit)
        self.times = HistoryWindow(history_limit)
        self.parsed_highs = HistoryWindow(history_limit)
        self.parsed_lows = HistoryWindow(history_limit)
        self.swing_high = Pivot()
        self.swing_low = Pivot()
        self.internal_high = Pivot()
        self.internal_low = Pivot()
        self.equal_high = Pivot()
        self.equal_low = Pivot()
        self.swing_trend = Trend()
        self.internal_trend = Trend()
        self.trailing = TrailingExtremes()
        self.internal_order_blocks: list = []
        self.swing_order_blocks: list = []
        self._atr = AtrCalculator(atr_length)
        self._cmr = CumulativeMeanRange()
        self.atr_value = math.nan
        self._fvg = (
            FvgTracker(fvg_auto_threshold, fvg_timeframe_seconds, max_fvg_gaps,
                       chart_timeframe_seconds) if fvg_enabled else None
        )
        self._levels = (
            {p: PeriodLevelTracker(p, levels_tz_offset_hours) for p in PERIODS}
            if mtf_levels_enabled
            else None
        )
        self.period_levels: dict | None = None
        self._bar_index = -1

    @property
    def fvg_gaps(self) -> list:
        return self._fvg.gaps if self._fvg is not None else []

    @property
    def bar_count(self) -> int:
        return self._bar_index + 1

    def process_bar(
        self,
        bar_time: int,
        open_: float,
        high: float,
        low: float,
        close: float,
        volume: float = 0.0,
    ) -> SmcUpdate:
        for name, value in (("open", open_), ("high", high), ("low", low), ("close", close)):
            if not math.isfinite(value):
                raise ValueError(f"nilai {name} tidak finite")
        if (not math.isfinite(bar_time) or bar_time < 0 or int(bar_time) != bar_time
                or not math.isfinite(volume) or volume < 0
                or min(open_, high, low, close) <= 0
                or not low <= open_ <= high or not low <= close <= high):
            raise ValueError("OHLCV/time tidak valid")
        if (self._fvg is not None and self._fvg._source_sec is not None
                and bar_time % self._fvg._source_sec != 0):
            raise ValueError("timestamp tidak aligned source timeframe")
        if self.times and bar_time <= self.times[-1]:
            raise ValueError("bar_time harus naik monoton")
        self._bar_index += 1
        t = self._bar_index
        prev_close = self.closes[-1] if self.closes else math.nan
        prev_levels = {
            "internal_high": self.internal_high.current_level,
            "internal_low": self.internal_low.current_level,
            "swing_high": self.swing_high.current_level,
            "swing_low": self.swing_low.current_level,
        }
        self.opens.append(open_)
        self.highs.append(high)
        self.lows.append(low)
        self.closes.append(close)
        self.times.append(bar_time)
        atr = self._atr.update(high, low, close)
        cmr = self._cmr.update(high, low, close)
        self.atr_value = atr
        volatility = atr if self.ob_volatility_source == "atr" else cmr
        high_volatility_bar = (
            not math.isnan(volatility) and (high - low) >= 2 * volatility
        )
        self.parsed_highs.append(low if high_volatility_bar else high)
        self.parsed_lows.append(high if high_volatility_bar else low)
        update = SmcUpdate(bar_index=t, bar_time=bar_time)
        update_trailing(self.trailing, high, low, bar_time)
        if self._fvg is not None:
            update.mitigated_fvgs = self._fvg.mitigate(high, low)
        self._update_pivots(t, self.swing_length, "swing", update)
        self._update_pivots(t, self.internal_length, "internal", update)
        self._update_pivots(t, self.eq_bars, "equal", update)
        self._detect_breaks(t, True, prev_close, prev_levels, update)
        self._detect_breaks(t, False, prev_close, prev_levels, update)
        update.mitigated_internal_order_blocks = mitigate_order_blocks(
            self.internal_order_blocks, close, high, low, self.ob_mitigation
        )
        update.mitigated_swing_order_blocks = mitigate_order_blocks(
            self.swing_order_blocks, close, high, low, self.ob_mitigation
        )
        if self._fvg is not None:
            update.new_fvgs = self._fvg.detect(
                self.opens, self.highs, self.lows, self.closes, self.times, t
            )
        if self._levels is not None:
            self.period_levels = {
                period: tracker.update(high, low, bar_time)
                for period, tracker in self._levels.items()
            }
            update.levels = dict(self.period_levels)
        self._update_active_zones(update, close, high, low)
        update.swing_bias = self.swing_trend.bias
        update.internal_bias = self.internal_trend.bias
        update.atr = atr
        update.zones = compute_zones(self.trailing)
        update.strong_high = self.swing_trend.bias == BEARISH
        update.strong_low = self.swing_trend.bias == BULLISH
        return update

    def _update_active_zones(self, update, close, high, low):
        oldest = self.times[self.times.base_index]
        bull_source = close if self.ob_mitigation == "close" else low
        bear_source = close if self.ob_mitigation == "close" else high
        for active, new in (
            (self.active_internal_order_blocks, update.new_internal_order_blocks),
            (self.active_swing_order_blocks, update.new_swing_order_blocks),
        ):
            active[0:0] = new
            active[:] = [block for block in active if block.bar_time >= oldest and not (
                (block.bias == BULLISH and bull_source < block.bar_low)
                or (block.bias == BEARISH and bear_source > block.bar_high)
            )][:self.max_order_blocks]
        self.active_fvg_gaps[0:0] = update.new_fvgs
        self.active_fvg_gaps[:] = [gap for gap in self.active_fvg_gaps
                                  if gap.bar_time >= oldest and not (
                                      (gap.bias == BULLISH and low < gap.bottom)
                                      or (gap.bias == BEARISH and high > gap.top)
                                  )][:self.max_fvg_gaps]

    def _update_pivots(self, t: int, size: int, kind: str, update: SmcUpdate) -> None:
        if kind == "swing":
            detector = self._swing_leg
        elif kind == "internal":
            detector = self._internal_leg
        else:
            detector = self._equal_leg
        pivot_high, pivot_low = detector.update(self.highs, self.lows, t)
        if pivot_low:
            level = self.lows[t - size]
            pivot_time = self.times[t - size]
            if kind == "equal":
                pivot = self.equal_low
                if is_equal_level(pivot.current_level, level, self.eq_threshold, self.atr_value):
                    update.equal_levels.append(
                        EqualLevelEvent(
                            "eql", pivot.current_level, level, pivot.bar_time, pivot_time, t
                        )
                    )
            elif kind == "internal":
                pivot = self.internal_low
            else:
                pivot = self.swing_low
            pivot.last_level = pivot.current_level
            pivot.current_level = level
            pivot.crossed = False
            pivot.bar_time = pivot_time
            pivot.bar_index = t - size
            if kind == "swing":
                self.trailing.bottom = level
                self.trailing.bar_time = pivot_time
                self.trailing.bar_index = t - size
                self.trailing.last_bottom_time = pivot_time
        elif pivot_high:
            level = self.highs[t - size]
            pivot_time = self.times[t - size]
            if kind == "equal":
                pivot = self.equal_high
                if is_equal_level(pivot.current_level, level, self.eq_threshold, self.atr_value):
                    update.equal_levels.append(
                        EqualLevelEvent(
                            "eqh", pivot.current_level, level, pivot.bar_time, pivot_time, t
                        )
                    )
            elif kind == "internal":
                pivot = self.internal_high
            else:
                pivot = self.swing_high
            pivot.last_level = pivot.current_level
            pivot.current_level = level
            pivot.crossed = False
            pivot.bar_time = pivot_time
            pivot.bar_index = t - size
            if kind == "swing":
                self.trailing.top = level
                self.trailing.bar_time = pivot_time
                self.trailing.bar_index = t - size
                self.trailing.last_top_time = pivot_time

    def _detect_breaks(
        self,
        t: int,
        internal: bool,
        prev_close: float,
        prev_levels: dict[str, float],
        update: SmcUpdate,
    ) -> None:
        close = self.closes[t]
        bullish_bar, bearish_bar = confluence_bars(
            self.opens[t],
            self.highs[t],
            self.lows[t],
            close,
            self.confluence_filter,
            self.strict_parity,
        )
        scope = SCOPE_INTERNAL if internal else SCOPE_SWING
        trend = self.internal_trend if internal else self.swing_trend
        blocks = self.internal_order_blocks if internal else self.swing_order_blocks
        new_blocks = (
            update.new_internal_order_blocks if internal else update.new_swing_order_blocks
        )
        pivot = self.internal_high if internal else self.swing_high
        prev_level = prev_levels["internal_high" if internal else "swing_high"]
        extra = True
        if internal:
            a = self.internal_high.current_level
            b = self.swing_high.current_level
            extra = (
                not math.isnan(a) and not math.isnan(b) and a != b and bullish_bar
            )
        if (
            crossed_over(close, prev_close, pivot.current_level, prev_level)
            and not pivot.crossed
            and extra
        ):
            tag = CHOCH if trend.bias == BEARISH else BOS
            pivot.crossed = True
            trend.bias = BULLISH
            update.structure_breaks.append(
                StructureBreak(
                    scope, BULLISH, tag, pivot.current_level, pivot.bar_time, pivot.bar_index, t
                )
            )
            block = store_order_block(
                blocks,
                self.parsed_highs,
                self.parsed_lows,
                self.times,
                pivot.bar_index,
                t,
                BULLISH,
                self.max_order_blocks,
            )
            if block is not None:
                new_blocks.append(block)
        pivot = self.internal_low if internal else self.swing_low
        prev_level = prev_levels["internal_low" if internal else "swing_low"]
        extra = True
        if internal:
            a = self.internal_low.current_level
            b = self.swing_low.current_level
            extra = (
                not math.isnan(a) and not math.isnan(b) and a != b and bearish_bar
            )
        if (
            crossed_under(close, prev_close, pivot.current_level, prev_level)
            and not pivot.crossed
            and extra
        ):
            tag = CHOCH if trend.bias == BULLISH else BOS
            pivot.crossed = True
            trend.bias = BEARISH
            update.structure_breaks.append(
                StructureBreak(
                    scope, BEARISH, tag, pivot.current_level, pivot.bar_time, pivot.bar_index, t
                )
            )
            block = store_order_block(
                blocks,
                self.parsed_highs,
                self.parsed_lows,
                self.times,
                pivot.bar_index,
                t,
                BEARISH,
                self.max_order_blocks,
            )
            if block is not None:
                new_blocks.append(block)
