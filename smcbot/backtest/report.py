import csv
import json
from datetime import UTC, datetime
from pathlib import Path

from smcbot.backtest.runner import BacktestResult
from smcbot.stats.metrics import compute_trade_stats


def build_summary(result: BacktestResult) -> dict:
    trades = [t.as_dict() for t in result.trades]
    equity_values = [value for _, value in result.equity_curve]
    stats = compute_trade_stats(trades, equity_values)
    stats.update(
        {
            "pair": result.pair,
            "timeframe": result.timeframe,
            "initial_balance": result.initial_balance,
            "final_balance": result.final_balance,
            "return_pct": (
                (result.final_balance - result.initial_balance)
                / result.initial_balance
                * 100
                if result.initial_balance > 0
                else None
            ),
            "bars": len(result.equity_curve),
            "signals_total": result.signals_total,
            "signals_rejected_sizing": result.signals_rejected,
            "risk_blocks": result.risk_blocks,
        }
    )
    return stats


def save_report(result: BacktestResult, data_root: Path) -> Path:
    timestamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    run_dir = data_root / "backtest" / "runs" / f"{timestamp}-{result.pair}"
    run_dir.mkdir(parents=True, exist_ok=True)
    summary = build_summary(result)
    (run_dir / "summary.json").write_text(
        json.dumps(summary, indent=1, ensure_ascii=False)
    )
    with (run_dir / "trades.csv").open("w", newline="") as handle:
        fieldnames = [
            "pair",
            "profile",
            "entry_time",
            "exit_time",
            "entry_price",
            "exit_price",
            "quantity",
            "initial_stop",
            "pnl",
            "r_multiple",
            "exit_reason",
            "bars_held",
            "duration_sec",
        ]
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for trade in result.trades:
            writer.writerow(trade.as_dict())
    with (run_dir / "equity.csv").open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["time", "equity"])
        for bar_time, equity in result.equity_curve:
            writer.writerow([bar_time, equity])
    return run_dir
