import csv
import json
from pathlib import Path

import pytest

from smcbot.backtest.report import build_summary, save_report
from smcbot.backtest.runner import BacktestRunner
from smcbot.settings.resolve import PairParams
from smcbot.settings.schema import (
    EntrySettings,
    ExitSettings,
    PaperSettings,
    RiskSettings,
    SmcSettings,
    StopSettings,
    TrailingSettings,
)
from smcbot.strategy.model import Candle

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


def load_fixture_candles():
    with (FIXTURES / "sample_ohlc.csv").open() as handle:
        return [
            Candle(
                int(row["time"]),
                float(row["open"]),
                float(row["high"]),
                float(row["low"]),
                float(row["close"]),
                1.0,
            )
            for row in csv.DictReader(handle)
        ]


def make_runner(**overrides):
    params = PairParams(
        pair="btc_idr",
        timeframe="15",
        risk_pct=overrides.pop("risk_pct", 1.0),
        entry=overrides.pop(
            "entry", EntrySettings(profiles=["structure_break"], structure_level="both")
        ),
        stop=overrides.pop("stop", StopSettings(atr_buffer_k=0.0)),
        trailing=overrides.pop("trailing", TrailingSettings()),
        exit=overrides.pop("exit", ExitSettings()),
    )
    smc = overrides.pop(
        "smc",
        SmcSettings(swing_length=10, internal_length=3, eq_bars=3),
    )
    runner = BacktestRunner(
        pair_params=params,
        smc_settings=smc,
        risk_settings=overrides.pop("risk_settings", RiskSettings()),
        paper=overrides.pop("paper", PaperSettings()),
        qty_increment=1e-8,
        min_qty=1e-8,
        min_quote=10.0,
        engine_overrides={"atr_length": overrides.pop("atr_length", 20)},
    )
    assert not overrides
    return runner


def test_backtest_runs_and_accounting_consistent():
    candles = load_fixture_candles()
    runner = make_runner()
    result = runner.run(candles)
    assert len(result.equity_curve) == len(candles)
    assert result.trades
    total_pnl = sum(t.pnl for t in result.trades)
    assert result.final_balance == pytest.approx(
        result.initial_balance + total_pnl, rel=1e-9
    )
    for trade in result.trades:
        assert trade.exit_time >= trade.entry_time
        assert trade.quantity > 0
        assert trade.initial_stop < trade.entry_price


def test_backtest_deterministic():
    candles = load_fixture_candles()
    result_a = make_runner().run(candles)
    result_b = make_runner().run(candles)
    assert [t.as_dict() for t in result_a.trades] == [t.as_dict() for t in result_b.trades]
    assert result_a.equity_curve == result_b.equity_curve


def test_conservative_sl_first_when_sl_and_tp_same_bar():
    candles = [
        Candle(1000, 100.0, 101.0, 99.0, 100.0),
        Candle(1060, 100.0, 101.0, 99.5, 100.5),
        Candle(1120, 100.5, 104.0, 100.0, 103.5),
        Candle(1180, 103.5, 110.0, 95.0, 100.0),
    ]
    from smcbot.positions.manager import Position, PositionTracker

    position = Position(
        position_id="x",
        pair="btc_idr",
        entry_price=100.0,
        quantity=1.0,
        stop_price=98.0,
        initial_stop=98.0,
        opened_at=1000,
        fee_buy_pct=0.2,
        fee_sell_pct=0.2,
    )
    tracker = PositionTracker(
        position,
        TrailingSettings(),
        ExitSettings(take_profit_r=2.0),
    )
    bar = candles[3]
    actions = tracker.on_price(bar.low)
    assert actions[0].kind == "exit"
    assert actions[0].reason == "stop_loss"
    assert tracker.closed


def test_report_files_written(tmp_path: Path):
    candles = load_fixture_candles()
    result = make_runner().run(candles)
    run_dir = save_report(result, tmp_path)
    assert (run_dir / "summary.json").is_file()
    assert (run_dir / "trades.csv").is_file()
    assert (run_dir / "equity.csv").is_file()
    summary = json.loads((run_dir / "summary.json").read_text())
    assert summary["pair"] == "btc_idr"
    assert summary["total_trades"] == len(result.trades)
    assert str(run_dir).startswith(str(tmp_path / "backtest" / "runs"))


def test_summary_contains_core_metrics():
    candles = load_fixture_candles()
    result = make_runner().run(candles)
    summary = build_summary(result)
    for key in (
        "win_rate_pct",
        "profit_factor",
        "expectancy_r",
        "max_drawdown_pct",
        "pnl_per_pair",
        "return_pct",
    ):
        assert key in summary
