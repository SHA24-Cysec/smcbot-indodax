import math
from dataclasses import dataclass, field

from smcbot.settings.schema import ExitSettings, TrailingSettings
from smcbot.smc.model import BEARISH, CHOCH, SCOPE_SWING, SmcUpdate

EXIT_STOP_LOSS = "stop_loss"
EXIT_TAKE_PROFIT = "take_profit"
EXIT_TIME_STOP = "time_stop"
EXIT_BEARISH_CHOCH = "bearish_choch"
EXIT_MANUAL = "manual"


@dataclass(frozen=True)
class PositionAction:
    kind: str
    reason: str
    price: float


@dataclass
class Position:
    position_id: str
    pair: str
    entry_price: float
    quantity: float
    stop_price: float
    initial_stop: float
    opened_at: int
    fee_buy_pct: float
    fee_sell_pct: float
    profile: str = ""
    trailing_active: bool = False
    highest_close: float = math.nan
    bars_held: int = 0
    meta: dict = field(default_factory=dict)

    @property
    def r_distance(self) -> float:
        return self.entry_price - self.initial_stop

    def breakeven_price(self) -> float:
        fee_buy = self.fee_buy_pct / 100
        fee_sell = self.fee_sell_pct / 100
        return self.entry_price * (1 + fee_buy) / (1 - fee_sell)

    def unrealized_r(self, price: float) -> float:
        if self.r_distance <= 0:
            return 0.0
        return (price - self.entry_price) / self.r_distance


class PositionTracker:
    def __init__(self, position: Position, trailing: TrailingSettings, exits: ExitSettings):
        self.position = position
        self._trailing = trailing
        self._exits = exits
        self.closed = False
        self._activation_price = position.entry_price + trailing.activation_r * position.r_distance
        self._take_profit_price = (
            position.entry_price + exits.take_profit_r * position.r_distance
            if exits.take_profit_r is not None
            else None
        )

    @property
    def activation_price(self) -> float:
        return self._activation_price

    @property
    def take_profit_price(self) -> float | None:
        return self._take_profit_price

    def _exit(self, reason: str, price: float) -> PositionAction:
        self.closed = True
        return PositionAction("exit", reason, price)

    def _move_stop(self, candidate: float, reason: str) -> PositionAction | None:
        if candidate <= self.position.stop_price:
            return None
        self.position.stop_price = candidate
        return PositionAction("sl_moved", reason, candidate)

    def on_price(self, price: float) -> list[PositionAction]:
        if self.closed or not math.isfinite(price) or price <= 0:
            return []
        actions: list[PositionAction] = []
        position = self.position
        if price <= position.stop_price:
            actions.append(self._exit(EXIT_STOP_LOSS, position.stop_price))
            return actions
        if not position.trailing_active and price >= self._activation_price:
            position.trailing_active = True
            actions.append(PositionAction("trail_activated", "aktivasi_r", price))
            breakeven = position.breakeven_price()
            if breakeven < price:
                moved = self._move_stop(breakeven, "breakeven")
                if moved is not None:
                    actions.append(moved)
        if self._take_profit_price is not None and price >= self._take_profit_price:
            actions.append(self._exit(EXIT_TAKE_PROFIT, self._take_profit_price))
        return actions

    def on_bar_close(
        self, close: float, structure_low: float, atr: float
    ) -> list[PositionAction]:
        if self.closed:
            return []
        actions: list[PositionAction] = []
        position = self.position
        position.bars_held += 1
        if math.isnan(position.highest_close) or close > position.highest_close:
            position.highest_close = close
        if (
            self._exits.time_stop_bars is not None
            and position.bars_held >= self._exits.time_stop_bars
        ):
            actions.append(self._exit(EXIT_TIME_STOP, close))
            return actions
        if position.trailing_active:
            candidate = self._trailing_candidate(structure_low, atr)
            if candidate is not None and candidate < close:
                moved = self._move_stop(candidate, f"trailing_{self._trailing.mode}")
                if moved is not None:
                    actions.append(moved)
        return actions

    def _trailing_candidate(self, structure_low: float, atr: float) -> float | None:
        mode = self._trailing.mode
        position = self.position
        if mode == "structure":
            if math.isnan(structure_low):
                return None
            return structure_low
        if mode == "atr":
            if math.isnan(atr) or math.isnan(position.highest_close):
                return None
            return position.highest_close - self._trailing.atr_k * atr
        if math.isnan(position.highest_close):
            return None
        return position.highest_close * (1 - self._trailing.percent / 100)

    def on_smc_update(self, update: SmcUpdate, close: float) -> list[PositionAction]:
        if self.closed or not self._exits.on_bearish_swing_choch:
            return []
        bearish_choch = any(
            b.scope == SCOPE_SWING and b.direction == BEARISH and b.tag == CHOCH
            for b in update.structure_breaks
        )
        if bearish_choch:
            return [self._exit(EXIT_BEARISH_CHOCH, close)]
        return []
