from smcbot.risk.kill_switch import KillSwitch
from smcbot.risk.limits import RiskLimits
from smcbot.settings.schema import RiskSettings

NOW = 1_700_000_000


def test_defaults_allow_everything():
    limits = RiskLimits(RiskSettings())
    allowed, _ = limits.check_entry("btc_idr", NOW, [("btc_idr", 5_000_000)], 10_000_000)
    assert allowed


def test_one_position_per_pair():
    limits = RiskLimits(RiskSettings(one_position_per_pair=True))
    allowed, reason = limits.check_entry("btc_idr", NOW, [("btc_idr", 1.0)], 100.0)
    assert not allowed
    assert reason == "sudah_ada_posisi_pair"
    allowed, _ = limits.check_entry("eth_idr", NOW, [("btc_idr", 1.0)], 100.0)
    assert allowed


def test_max_open_positions_and_exposure():
    limits = RiskLimits(RiskSettings(max_open_positions=2))
    allowed, reason = limits.check_entry(
        "doge_idr", NOW, [("btc_idr", 1.0), ("eth_idr", 1.0)], 100.0
    )
    assert not allowed
    assert reason == "maks_posisi_terbuka"
    limits = RiskLimits(RiskSettings(max_total_exposure_pct=50.0))
    allowed, reason = limits.check_entry("btc_idr", NOW, [("eth_idr", 60.0)], 100.0)
    assert not allowed
    assert reason == "maks_eksposur"


def test_daily_loss_limit_blocks_until_next_day():
    limits = RiskLimits(RiskSettings(daily_loss_limit_pct=5.0))
    limits.on_trade_closed(NOW, -6.0)
    allowed, reason = limits.check_entry("btc_idr", NOW, [], 100.0)
    assert not allowed
    assert reason == "batas_rugi_harian"
    allowed, _ = limits.check_entry("btc_idr", NOW + 86400, [], 100.0)
    assert allowed


def test_cooldown_after_consecutive_losses():
    limits = RiskLimits(RiskSettings(cooldown_after_losses=2, cooldown_minutes=30))
    limits.on_trade_closed(NOW, -1.0)
    allowed, _ = limits.check_entry("btc_idr", NOW, [], 100.0)
    assert allowed
    limits.on_trade_closed(NOW, -1.0)
    allowed, reason = limits.check_entry("btc_idr", NOW + 60, [], 100.0)
    assert not allowed
    assert reason == "cooldown_aktif"
    allowed, _ = limits.check_entry("btc_idr", NOW + 31 * 60, [], 100.0)
    assert allowed
    limits.on_trade_closed(NOW + 32 * 60, 2.0)
    limits.on_trade_closed(NOW + 33 * 60, -1.0)
    allowed, _ = limits.check_entry("btc_idr", NOW + 34 * 60, [], 100.0)
    assert allowed


def test_kill_switch_states():
    switch = KillSwitch()
    assert not switch.entries_blocked
    switch.pause_entries()
    assert switch.entries_blocked
    assert not switch.flatten_requested
    switch.flatten_all()
    assert switch.flatten_requested
    switch.reset()
    assert switch.state == "none"


def test_day_key_wib_bukan_utc():
    # 2026-11-30 20:00 UTC = 2026-12-01 03:00 WIB
    import calendar

    from smcbot.risk.limits import day_key_wib

    ts = calendar.timegm((2026, 11, 30, 20, 0, 0))
    assert day_key_wib(ts) == "2026-12-01"
    ts2 = calendar.timegm((2026, 11, 30, 10, 0, 0))
    assert day_key_wib(ts2) == "2026-11-30"


def test_batas_rugi_harian_reset_tengah_malam_wib():
    import calendar

    from smcbot.risk.limits import RiskLimits
    from smcbot.settings.schema import RiskSettings

    limits = RiskLimits(RiskSettings(daily_loss_limit_pct=3.0))
    siang = calendar.timegm((2026, 11, 30, 5, 0, 0))  # 12:00 WIB
    limits.on_trade_closed(siang, -400_000.0)  # -4% dari 10 juta
    allowed, reason = limits.check_entry("btc_idr", siang + 60, [], 10_000_000.0)
    assert not allowed and reason == "batas_rugi_harian"
    # 17:30 UTC = 00:30 WIB hari berikutnya -> reset
    besok_wib = calendar.timegm((2026, 11, 30, 17, 30, 0))
    allowed, _ = limits.check_entry("btc_idr", besok_wib, [], 10_000_000.0)
    assert allowed


def test_seed_from_closed_trades_hanya_hari_ini_wib():
    import calendar

    from smcbot.risk.limits import RiskLimits
    from smcbot.settings.schema import RiskSettings

    limits = RiskLimits(RiskSettings(daily_loss_limit_pct=3.0))
    now = calendar.timegm((2026, 11, 30, 5, 0, 0))  # 12:00 WIB 30 Nov
    rows = [
        {"closed_at_utc": "2026-11-30T03:00:00Z", "realized_pnl": -200_000.0},
        {"closed_at_utc": "2026-11-30T04:30:00+00:00", "realized_pnl": -150_000.0},
        {"closed_at_utc": "2026-11-29T10:00:00Z", "realized_pnl": -900_000.0},  # kemarin
        {"closed_at_utc": None, "realized_pnl": -50_000.0},  # belum tutup
        {"closed_at_utc": "2026-11-30T02:00:00Z", "realized_pnl": None},
    ]
    total = limits.seed_from_closed_trades(rows, now)
    assert total == -350_000.0
    allowed, reason = limits.check_entry("btc_idr", now, [], 10_000_000.0)
    assert not allowed and reason == "batas_rugi_harian"


def test_resolve_backtest_pair():
    from smcbot.__main__ import resolve_backtest_pair
    from smcbot.settings.schema import AppSettings, PairSettings, ScannerSettings

    cfg_manual = AppSettings(pairs=[PairSettings(pair="btc_idr", timeframe="60")])
    assert resolve_backtest_pair(cfg_manual, None).pair == "btc_idr"
    assert resolve_backtest_pair(cfg_manual, "btc_idr").timeframe == "60"
    # pair di luar config -> sintetis pakai timeframe scanner
    cfg_scanner = AppSettings(
        pairs=[], scanner=ScannerSettings(enabled=True, timeframe="15")
    )
    sintetis = resolve_backtest_pair(cfg_scanner, "doge_idr")
    assert sintetis.pair == "doge_idr" and sintetis.timeframe == "15"
    assert resolve_backtest_pair(cfg_scanner, None) is None
    assert resolve_backtest_pair(cfg_scanner, "DOGE-IDR") is None
