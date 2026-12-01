from dataclasses import dataclass, field


@dataclass(frozen=True)
class Candle:
    time: int
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0


@dataclass(frozen=True)
class CostContext:
    fee_buy_pct: float
    fee_sell_pct: float
    spread_pct: float = 0.0

    @property
    def round_trip_pct(self) -> float:
        return self.fee_buy_pct + self.fee_sell_pct + self.spread_pct


@dataclass(frozen=True)
class EntrySignal:
    bar_time: int
    bar_index: int
    profile: str
    entry_price: float
    stop_price: float
    stop_source: str
    r_distance: float
    meta: dict = field(default_factory=dict)
