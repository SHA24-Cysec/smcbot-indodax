from statistics import mean


def max_drawdown_pct(equity_values: list[float]) -> float:
    peak = float("-inf")
    worst = 0.0
    for value in equity_values:
        if value > peak:
            peak = value
        if peak > 0:
            drawdown = (peak - value) / peak * 100
            if drawdown > worst:
                worst = drawdown
    return worst


def compute_trade_stats(trades: list[dict], equity_values: list[float] | None = None) -> dict:
    total = len(trades)
    if total == 0:
        return {
            "total_trades": 0,
            "win_rate_pct": None,
            "profit_factor": None,
            "expectancy_r": None,
            "max_drawdown_pct": max_drawdown_pct(equity_values) if equity_values else None,
            "total_pnl": 0.0,
            "pnl_per_pair": {},
            "avg_duration_sec": None,
        }
    wins = [t for t in trades if t["pnl"] > 0]
    gross_profit = sum(t["pnl"] for t in trades if t["pnl"] > 0)
    gross_loss = abs(sum(t["pnl"] for t in trades if t["pnl"] < 0))
    pnl_per_pair: dict[str, float] = {}
    for trade in trades:
        pnl_per_pair[trade["pair"]] = pnl_per_pair.get(trade["pair"], 0.0) + trade["pnl"]
    durations = [t["duration_sec"] for t in trades if t.get("duration_sec") is not None]
    r_values = [t["r_multiple"] for t in trades if t.get("r_multiple") is not None]
    return {
        "total_trades": total,
        "win_rate_pct": len(wins) / total * 100,
        "profit_factor": (gross_profit / gross_loss) if gross_loss > 0 else None,
        "expectancy_r": mean(r_values) if r_values else None,
        "max_drawdown_pct": max_drawdown_pct(equity_values) if equity_values else None,
        "total_pnl": sum(t["pnl"] for t in trades),
        "pnl_per_pair": pnl_per_pair,
        "avg_duration_sec": mean(durations) if durations else None,
    }
