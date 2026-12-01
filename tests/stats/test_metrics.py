import pytest

from smcbot.stats.metrics import compute_trade_stats, max_drawdown_pct


def trade(pnl, pair="btc_idr", r=None, duration=3600):
    return {"pnl": pnl, "pair": pair, "r_multiple": r, "duration_sec": duration}


def test_max_drawdown():
    assert max_drawdown_pct([100, 120, 90, 110, 80]) == pytest.approx(100 * (120 - 80) / 120)
    assert max_drawdown_pct([100, 110, 120]) == 0.0
    assert max_drawdown_pct([]) == 0.0


def test_stats_empty():
    stats = compute_trade_stats([])
    assert stats["total_trades"] == 0
    assert stats["win_rate_pct"] is None


def test_stats_basic():
    trades = [
        trade(100.0, r=2.0),
        trade(-50.0, r=-1.0),
        trade(50.0, pair="eth_idr", r=1.0),
        trade(-25.0, pair="eth_idr", r=-0.5),
    ]
    stats = compute_trade_stats(trades, [1000, 1100, 1050, 1100, 1075])
    assert stats["total_trades"] == 4
    assert stats["win_rate_pct"] == pytest.approx(50.0)
    assert stats["profit_factor"] == pytest.approx(150 / 75)
    assert stats["expectancy_r"] == pytest.approx((2 - 1 + 1 - 0.5) / 4)
    assert stats["total_pnl"] == pytest.approx(75.0)
    assert stats["pnl_per_pair"]["btc_idr"] == pytest.approx(50.0)
    assert stats["pnl_per_pair"]["eth_idr"] == pytest.approx(25.0)
    assert stats["max_drawdown_pct"] > 0


def test_profit_factor_none_without_losses():
    stats = compute_trade_stats([trade(10.0, r=1.0)])
    assert stats["profit_factor"] is None
    assert stats["win_rate_pct"] == 100.0
