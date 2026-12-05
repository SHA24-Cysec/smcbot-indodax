import math
from dataclasses import dataclass, field

from smcbot.positions.manager import Position, PositionTracker
from smcbot.risk.limits import RiskLimits
from smcbot.risk.sizing import SizingRejected, compute_position_size
from smcbot.settings.resolve import PairParams, smc_engine_kwargs
from smcbot.settings.schema import PaperSettings, RiskSettings, SmcSettings
from smcbot.smc.engine import SmcEngine
from smcbot.strategy.model import Candle, CostContext
from smcbot.strategy.profiles import StrategyEngine


@dataclass(frozen=True)
class BacktestTrade:
    pair: str
    profile: str
    entry_time: int
    exit_time: int
    entry_price: float
    exit_price: float
    quantity: float
    initial_stop: float
    pnl: float
    r_multiple: float
    exit_reason: str
    bars_held: int

    def as_dict(self) -> dict:
        return {
            "pair": self.pair,
            "profile": self.profile,
            "entry_time": self.entry_time,
            "exit_time": self.exit_time,
            "entry_price": self.entry_price,
            "exit_price": self.exit_price,
            "quantity": self.quantity,
            "initial_stop": self.initial_stop,
            "pnl": self.pnl,
            "r_multiple": self.r_multiple,
            "exit_reason": self.exit_reason,
            "bars_held": self.bars_held,
            "duration_sec": self.exit_time - self.entry_time,
        }


@dataclass
class BacktestResult:
    pair: str
    timeframe: str
    trades: list[BacktestTrade] = field(default_factory=list)
    equity_curve: list[tuple[int, float]] = field(default_factory=list)
    initial_balance: float = 0.0
    final_balance: float = 0.0
    signals_total: int = 0
    signals_rejected: int = 0
    risk_blocks: int = 0


class BacktestRunner:
    def __init__(
        self,
        pair_params: PairParams,
        smc_settings: SmcSettings,
        risk_settings: RiskSettings,
        paper: PaperSettings,
        qty_increment: float,
        min_qty: float,
        min_quote: float,
        engine_overrides: dict | None = None,
    ):
        self._params = pair_params
        engine_kwargs = smc_engine_kwargs(smc_settings, pair_params.timeframe)
        engine_kwargs.update(engine_overrides or {})
        self._engine = SmcEngine(**engine_kwargs)
        self._strategy = StrategyEngine(pair_params.entry, pair_params.stop)
        self._limits = RiskLimits(risk_settings)
        self._paper = paper
        self._qty_increment = qty_increment
        self._min_qty = min_qty
        self._min_quote = min_quote
        self._cost = CostContext(
            fee_buy_pct=paper.fee_pct_taker,
            fee_sell_pct=paper.fee_pct_taker,
            spread_pct=0.0,
        )

    def run(self, candles: list[Candle]) -> BacktestResult:
        result = BacktestResult(
            pair=self._params.pair,
            timeframe=self._params.timeframe,
            initial_balance=self._paper.initial_balance_idr,
        )
        cash = self._paper.initial_balance_idr
        slippage = self._paper.slippage_pct / 100
        fee_buy = self._paper.fee_pct_taker / 100
        fee_sell = self._paper.fee_pct_taker / 100
        tracker: PositionTracker | None = None
        entry_fill = 0.0
        entry_cost = 0.0
        trade_count = 0

        def close_position(price: float, reason: str, bar_time: int) -> None:
            nonlocal cash, tracker, entry_fill, entry_cost
            position = tracker.position
            exit_fill = price * (1 - slippage)
            proceeds = position.quantity * exit_fill * (1 - fee_sell)
            pnl = proceeds - entry_cost
            risk_per_unit = entry_fill - position.initial_stop
            r_multiple = (
                pnl / (position.quantity * risk_per_unit) if risk_per_unit > 0 else 0.0
            )
            cash += proceeds
            result.trades.append(
                BacktestTrade(
                    pair=position.pair,
                    profile=position.profile,
                    entry_time=position.opened_at,
                    exit_time=bar_time,
                    entry_price=entry_fill,
                    exit_price=exit_fill,
                    quantity=position.quantity,
                    initial_stop=position.initial_stop,
                    pnl=pnl,
                    r_multiple=r_multiple,
                    exit_reason=reason,
                    bars_held=position.bars_held,
                )
            )
            self._limits.on_trade_closed(bar_time, pnl)
            tracker = None

        for candle in candles:
            if tracker is not None and not tracker.closed:
                for action in tracker.on_price(candle.low):
                    if action.kind == "exit":
                        close_position(action.price, action.reason, candle.time)
                if tracker is not None and not tracker.closed:
                    for action in tracker.on_price(candle.high):
                        if action.kind == "exit":
                            close_position(action.price, action.reason, candle.time)
            update = self._engine.process_bar(
                candle.time, candle.open, candle.high, candle.low, candle.close, candle.volume
            )
            self._strategy.observe(
                candle.time, candle.open, candle.high, candle.low, candle.close
            )
            if tracker is not None and not tracker.closed:
                structure_low = self._engine.internal_low.current_level
                if math.isnan(structure_low):
                    structure_low = self._engine.swing_low.current_level
                actions = tracker.on_smc_update(update, candle.close)
                if tracker is not None and not tracker.closed:
                    actions += tracker.on_bar_close(
                        candle.close, structure_low, self._engine.atr_value
                    )
                for action in actions:
                    if action.kind == "exit":
                        close_position(action.price, action.reason, candle.time)
            elif tracker is None:
                signal = self._strategy.on_bar(update, candle, self._engine, self._cost)
                if signal is not None:
                    result.signals_total += 1
                    allowed, _reason = self._limits.check_entry(
                        self._params.pair, candle.time, [], cash
                    )
                    if not allowed:
                        result.risk_blocks += 1
                    else:
                        fill_price = signal.entry_price * (1 + slippage)
                        try:
                            sizing = compute_position_size(
                                equity=cash,
                                risk_pct=self._params.risk_pct,
                                entry_price=fill_price,
                                stop_price=signal.stop_price,
                                balance_quote=cash,
                                qty_increment=self._qty_increment,
                                min_qty=self._min_qty,
                                min_quote=self._min_quote,
                                fee_buy_pct=self._paper.fee_pct_taker,
                            )
                        except SizingRejected:
                            result.signals_rejected += 1
                        else:
                            trade_count += 1
                            entry_fill = fill_price
                            entry_cost = sizing.quantity * fill_price * (1 + fee_buy)
                            cash -= entry_cost
                            position = Position(
                                position_id=f"bt-{self._params.pair}-{trade_count}",
                                pair=self._params.pair,
                                entry_price=fill_price,
                                quantity=sizing.quantity,
                                stop_price=signal.stop_price,
                                initial_stop=signal.stop_price,
                                opened_at=candle.time,
                                fee_buy_pct=self._paper.fee_pct_taker,
                                fee_sell_pct=self._paper.fee_pct_taker,
                                profile=signal.profile,
                            )
                            tracker = PositionTracker(
                                position, self._params.trailing, self._params.exit
                            )
            position_value = (
                tracker.position.quantity * candle.close
                if tracker is not None and not tracker.closed
                else 0.0
            )
            result.equity_curve.append((candle.time, cash + position_value))
        if tracker is not None and not tracker.closed:
            last = candles[-1]
            close_position(last.close, "akhir_data", last.time)
            result.equity_curve[-1] = (last.time, cash)
        result.final_balance = cash
        return result
