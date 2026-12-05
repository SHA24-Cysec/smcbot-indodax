import asyncio
from collections import deque
from dataclasses import dataclass, field


class EntrySlots:
    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.items: dict[str, float] = {}

    def isi(self, pair: str, nilai: float) -> None:
        self.items[pair] = nilai

    def lepas(self, pair: str) -> None:
        self.items.pop(pair, None)

    def ringkas(self) -> list[tuple[str, float]]:
        return list(self.items.items())


@dataclass
class PairState:
    pair: str
    timeframe: str | None = None
    risk_pct: float | None = None
    last_price: float | None = None
    change_24h_pct: float | None = None
    volume_idr_24h: float | None = None
    pump_gain_pct: float | None = None
    pump_volume_multiple: float | None = None
    spread_pct: float | None = None
    last_candle_time: int | None = None
    swing_bias: int = 0
    internal_bias: int = 0
    last_signal: str | None = None
    status: str = "warmup"
    position_id: str | None = None
    position_entry: float | None = None
    position_sl: float | None = None
    position_qty: float | None = None
    position_r: float | None = None
    trailing_active: bool = False


@dataclass
class BotState:
    mode: str = "paper"
    started_at: float = 0.0
    connected: bool = False
    api_latency_ms: float | None = None
    balance_idr: float = 0.0
    equity_idr: float = 0.0
    pnl_today: float = 0.0
    pnl_total: float = 0.0
    kill_state: str = "none"
    total_koin_bursa: int | None = None
    pairs: dict[str, PairState] = field(default_factory=dict)
    recent_events: deque = field(default_factory=lambda: deque(maxlen=400))
    equity_history: deque = field(default_factory=lambda: deque(maxlen=500))

    def pair(self, name: str) -> PairState:
        if name not in self.pairs:
            self.pairs[name] = PairState(pair=name)
        return self.pairs[name]

    def push_event(self, record: dict) -> None:
        self.recent_events.append(record)

    def push_equity(self, timestamp: float, equity: float) -> None:
        self.equity_history.append((timestamp, equity))
