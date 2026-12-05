import math
from datetime import UTC, datetime

from smcbot.settings.schema import EntrySettings, StopSettings
from smcbot.smc.model import (
    BEARISH,
    BULLISH,
    CHOCH,
    SCOPE_INTERNAL,
    SCOPE_SWING,
    OrderBlock,
    SmcUpdate,
)
from smcbot.strategy.heikin_ashi import HeikinAshiTracker
from smcbot.strategy.model import Candle, CostContext, EntrySignal
from smcbot.strategy.stops import compute_initial_stop, validate_stop


def _in_trading_hours(window: str | None, bar_time: int) -> bool:
    if window is None:
        return True
    start_raw, end_raw = window.split("-")
    start_h, start_m = (int(x) for x in start_raw.split(":"))
    end_h, end_m = (int(x) for x in end_raw.split(":"))
    moment = datetime.fromtimestamp(bar_time, tz=UTC)
    minutes = moment.hour * 60 + moment.minute
    start = start_h * 60 + start_m
    end = end_h * 60 + end_m
    if start <= end:
        return start <= minutes <= end
    return minutes >= start or minutes <= end


def entry_blocks(engine):
    return (list(getattr(engine, "active_internal_order_blocks", engine.internal_order_blocks))
            + list(getattr(engine, "active_swing_order_blocks", engine.swing_order_blocks)))


def nearest_bullish_ob(engine, price: float) -> OrderBlock | None:
    best: OrderBlock | None = None
    for block in entry_blocks(engine):
        if block.bias != BULLISH or block.bar_low >= price:
            continue
        if best is None or block.bar_high > best.bar_high:
            best = block
    return best


class StrategyEngine:
    def __init__(self, entry: EntrySettings, stop: StopSettings):
        self._entry = entry
        self._stop = stop
        self._last_swing_bull_choch_bar: int | None = None
        self._armed_ob: OrderBlock | None = None
        self._armed_at: int | None = None
        self._ha = HeikinAshiTracker()
        self.last_rejections: list[str] = []

    @property
    def ha_tracker(self) -> HeikinAshiTracker:
        return self._ha

    def observe(
        self, time: int, open: float, high: float, low: float, close: float
    ) -> None:
        self._ha.observe(time, open, high, low, close)

    def _scope_matches(self, scope: str) -> bool:
        level = self._entry.structure_level
        if level == "both":
            return True
        return scope == level

    def _track_state(self, update: SmcUpdate, engine) -> None:
        for break_event in update.structure_breaks:
            if (
                break_event.scope == SCOPE_SWING
                and break_event.direction == BULLISH
                and break_event.tag == CHOCH
            ):
                self._last_swing_bull_choch_bar = break_event.bar_index
        if self._armed_ob is not None:
            mitigated = (
                self._armed_ob in update.mitigated_internal_order_blocks
                or self._armed_ob in update.mitigated_swing_order_blocks
            )
            if (mitigated or self._armed_ob not in entry_blocks(engine)
                    or engine.swing_trend.bias == BEARISH):
                self._armed_ob = None
                self._armed_at = None
        bullish_breaks = [
            b for b in update.structure_breaks if b.direction == BULLISH
        ]
        if bullish_breaks:
            candidates = [
                b
                for b in update.new_internal_order_blocks + update.new_swing_order_blocks
                if b.bias == BULLISH and b in entry_blocks(engine)
            ]
            block = candidates[0] if candidates else None
            if block is None:
                block = nearest_bullish_ob(engine, update_close(update, engine))
            if block is not None:
                self._armed_ob = block
                self._armed_at = update.bar_index

    def _find_trigger(
        self, update: SmcUpdate, candle: Candle, engine
    ) -> tuple[str, OrderBlock | None] | None:
        bullish_breaks = [b for b in update.structure_breaks if b.direction == BULLISH]
        internal_breaks = [b for b in bullish_breaks if b.scope == SCOPE_INTERNAL]
        for profile in self._entry.profiles:
            if profile == "structure_break":
                matching = [b for b in bullish_breaks if self._scope_matches(b.scope)]
                if matching:
                    block = self._newest_bullish_block(update, engine)
                    return "structure_break", block
            elif profile == "mtf_confirm":
                if internal_breaks and self._swing_context_bullish(update, engine):
                    block = self._newest_bullish_block(update, engine)
                    return "mtf_confirm", block
            elif profile == "ob_retest":
                trigger = self._check_ob_retest(update, candle)
                if trigger is not None:
                    return "ob_retest", trigger
        return None

    def _newest_bullish_block(self, update: SmcUpdate, engine) -> OrderBlock | None:
        for block in update.new_internal_order_blocks + update.new_swing_order_blocks:
            if block.bias == BULLISH and block in entry_blocks(engine):
                return block
        return None

    def _swing_context_bullish(self, update: SmcUpdate, engine) -> bool:
        if engine.swing_trend.bias == BULLISH:
            return True
        if self._last_swing_bull_choch_bar is None:
            return False
        window = self._entry.mtf_confirm_choch_window
        return update.bar_index - self._last_swing_bull_choch_bar <= window

    def _check_ob_retest(self, update: SmcUpdate, candle: Candle) -> OrderBlock | None:
        block = self._armed_ob
        if block is None or self._armed_at is None:
            return None
        if update.bar_index <= self._armed_at:
            return None
        touched = candle.low <= block.bar_high
        if not touched or candle.close < block.bar_low:
            return None
        if self._entry.ob_retest_confirmation == "bullish_close":
            confirmed = candle.close > candle.open
        else:
            confirmed = any(
                b.scope == SCOPE_INTERNAL and b.direction == BULLISH
                for b in update.structure_breaks
            )
        if not confirmed:
            return None
        self._armed_ob = None
        self._armed_at = None
        return block

    def _passes_filters(
        self, update: SmcUpdate, candle: Candle, engine, cost: CostContext
    ) -> bool:
        filters = self._entry.filters
        if filters.require_swing_trend_bullish and engine.swing_trend.bias != BULLISH:
            self.last_rejections.append("filter_trend_swing")
            return False
        if filters.require_discount_zone:
            zones = update.zones
            if zones is None or not (
                zones.discount_bottom <= candle.close <= zones.discount_top
            ):
                self.last_rejections.append("filter_zona_discount")
                return False
        if filters.require_unmitigated_fvg:
            if not self._has_nearby_bullish_fvg(engine, candle.close, filters.fvg_max_distance_pct):
                self.last_rejections.append("filter_fvg")
                return False
        heikin_ashi = filters.heikin_ashi
        if heikin_ashi.enabled:
            if self._ha.streak(heikin_ashi.mode) < heikin_ashi.min_consecutive:
                self.last_rejections.append("filter_heikin_ashi")
                return False
        if filters.min_volume_quote is not None:
            if candle.volume * candle.close < filters.min_volume_quote:
                self.last_rejections.append("filter_volume")
                return False
        if filters.max_spread_pct is not None and cost.spread_pct > filters.max_spread_pct:
            self.last_rejections.append("filter_spread")
            return False
        if not _in_trading_hours(filters.trading_hours_utc, candle.time):
            self.last_rejections.append("filter_jam_trading")
            return False
        return True

    def _has_nearby_bullish_fvg(self, engine, price: float, max_distance_pct: float) -> bool:
        for gap in getattr(engine, "active_fvg_gaps", engine.fvg_gaps):
            if gap.bias != BULLISH:
                continue
            distance_pct = (price - gap.top) / price * 100
            if price >= gap.bottom and distance_pct <= max_distance_pct:
                return True
        return False

    def on_bar(
        self, update: SmcUpdate, candle: Candle, engine, cost: CostContext
    ) -> EntrySignal | None:
        self.last_rejections = []
        self._track_state(update, engine)
        trigger = self._find_trigger(update, candle, engine)
        if trigger is None:
            return None
        profile, trigger_block = trigger
        if not self._passes_filters(update, candle, engine, cost):
            return None
        entry_price = candle.close
        if trigger_block is not None and trigger_block.bias == BULLISH:
            ob_low: float | None = trigger_block.bar_low
        else:
            nearest = nearest_bullish_ob(engine, entry_price)
            ob_low = nearest.bar_low if nearest is not None else None
        stop_price, stop_source = compute_initial_stop(
            entry_price,
            self._stop.source,
            ob_low,
            engine.internal_low.current_level,
            engine.swing_low.current_level,
            engine.atr_value,
            self._stop.atr_buffer_k,
        )
        if stop_price is None:
            self.last_rejections.append(stop_source)
            return None
        valid, reason = validate_stop(entry_price, stop_price, cost, self._stop.max_sl_pct)
        if not valid:
            self.last_rejections.append(reason)
            return None
        meta: dict = {
            "atr": None if math.isnan(engine.atr_value) else engine.atr_value,
            "swing_bias": engine.swing_trend.bias,
            "internal_bias": engine.internal_trend.bias,
        }
        if self._entry.filters.heikin_ashi.enabled:
            meta["ha_streak"] = self._ha.streak(self._entry.filters.heikin_ashi.mode)
        return EntrySignal(
            bar_time=candle.time,
            bar_index=update.bar_index,
            profile=profile,
            entry_price=entry_price,
            stop_price=stop_price,
            stop_source=stop_source,
            r_distance=entry_price - stop_price,
            meta=meta,
        )


def update_close(update: SmcUpdate, engine) -> float:
    return engine.closes[update.bar_index]
