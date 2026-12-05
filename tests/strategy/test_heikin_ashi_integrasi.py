import asyncio
import csv
from pathlib import Path
from types import SimpleNamespace

import pytest

import smcbot.scheduler.loop as loop_module
from smcbot.backtest.report import build_summary
from smcbot.backtest.runner import BacktestRunner
from smcbot.positions.manager import Position, PositionTracker
from smcbot.scheduler.loop import PairWorker
from smcbot.scheduler.state import PairState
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
from smcbot.smc.engine import SmcEngine
from smcbot.strategy.heikin_ashi import HeikinAshiTracker
from smcbot.strategy.model import Candle
from smcbot.strategy.profiles import StrategyEngine

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"

BARS = [
    (60, 10.0, 12.0, 9.0, 11.0),
    (120, 11.0, 13.0, 10.5, 12.5),
    (180, 12.5, 14.0, 11.5, 12.0),
    (240, 13.5, 15.0, 13.0, 14.5),
    (300, 14.5, 16.0, 14.0, 15.5),
    (360, 15.5, 16.5, 15.25, 15.75),
]

BARS_LEBIH = BARS + [
    (420, 15.75, 16.6, 15.5, 16.0),
    (480, 16.0, 16.8, 15.7, 16.4),
]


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


def make_runner(filters):
    params = PairParams(
        pair="btc_idr",
        timeframe="15",
        risk_pct=1.0,
        entry=EntrySettings(
            profiles=["structure_break"], structure_level="both", filters=filters
        ),
        stop=StopSettings(atr_buffer_k=0.0),
        trailing=TrailingSettings(),
        exit=ExitSettings(),
    )
    return BacktestRunner(
        pair_params=params,
        smc_settings=SmcSettings(swing_length=10, internal_length=3, eq_bars=3),
        risk_settings=RiskSettings(),
        paper=PaperSettings(),
        qty_increment=1e-8,
        min_qty=1e-8,
        min_quote=10.0,
        engine_overrides={"atr_length": 20},
    )


def test_backtest_off_identik_dengan_tanpa_blok_heikin_ashi():
    candles = load_fixture_candles()
    tanpa_blok = build_summary(make_runner({}).run(candles))
    eksplisit_off = build_summary(
        make_runner({"heikin_ashi": {"enabled": False}}).run(candles)
    )
    assert tanpa_blok == eksplisit_off
    assert tanpa_blok["total_trades"] > 0


def test_backtest_on_mengubah_hasil_tapi_tetap_konsisten():
    candles = load_fixture_candles()
    off = make_runner({}).run(candles)
    on = make_runner(
        {"heikin_ashi": {"enabled": True, "mode": "strong", "min_consecutive": 1}}
    ).run(candles)
    assert len(on.trades) < len(off.trades)
    assert sum(t.pnl for t in on.trades) == pytest.approx(
        on.final_balance - on.initial_balance, rel=1e-9
    )
    assert len(on.equity_curve) == len(candles)


def test_backtest_observe_maju_tanpa_posisi_terbuka():
    candles = load_fixture_candles()
    runner = make_runner({"heikin_ashi": {"enabled": True, "min_consecutive": 10}})
    result = runner.run(candles)
    assert result.trades == []
    harapan = HeikinAshiTracker()
    for c in candles:
        harapan.observe(c.time, c.open, c.high, c.low, c.close)
    akhir = harapan.last
    nyata = runner._strategy.ha_tracker.last
    assert nyata == akhir
    assert runner._strategy.ha_tracker.streak("bullish") == harapan.streak("bullish")


def buat_worker(entry: EntrySettings) -> PairWorker:
    worker = object.__new__(PairWorker)
    worker.params = PairParams(
        pair="btc_idr",
        timeframe="15",
        risk_pct=1.0,
        entry=entry,
        stop=StopSettings(atr_buffer_k=0.0),
        trailing=TrailingSettings(),
        exit=ExitSettings(),
    )
    worker.engine = SmcEngine(swing_length=10, internal_length=3, atr_length=20)
    worker.strategy = StrategyEngine(entry, worker.params.stop)
    worker.tf_seconds = 900
    worker.tracker = None
    worker.info = SimpleNamespace(trade_fee_percent_taker=0.2, symbol="btcidr")
    worker.last_spread_pct = 0.0
    worker.logger = SimpleNamespace(log=lambda *args, **kwargs: None)
    worker.limits = SimpleNamespace(
        settings=SimpleNamespace(max_spread_pct=None, min_depth_multiple=None)
    )
    worker.kill_switch = SimpleNamespace(entries_blocked=True)
    state = PairState(pair="btc_idr")
    worker.pair_state = lambda: state
    worker.detector = loop_module.CandleCloseDetector(900)
    return worker


def entry_ha_aktif() -> EntrySettings:
    return EntrySettings(
        profiles=["structure_break"],
        structure_level="both",
        filters={"heikin_ashi": {"enabled": True, "mode": "strong", "min_consecutive": 1}},
    )


def test_loop_observe_maju_saat_posisi_terbuka():
    worker = buat_worker(entry_ha_aktif())
    for bar in BARS[:5]:
        asyncio.run(worker._on_closed_candle(Candle(*bar, 1.0)))
    assert worker.strategy.ha_tracker.streak("strong") == 4
    worker.tracker = PositionTracker(
        Position(
            position_id="p",
            pair="btc_idr",
            entry_price=11.0,
            quantity=1.0,
            stop_price=1.0,
            initial_stop=1.0,
            opened_at=0,
            fee_buy_pct=0.0,
            fee_sell_pct=0.0,
        ),
        TrailingSettings(),
        ExitSettings(),
    )
    asyncio.run(worker._on_closed_candle(Candle(*BARS[5], 1.0)))
    assert worker.strategy.ha_tracker.streak("strong") == 5
    assert worker.tracker.position.bars_held == 1


def test_loop_observe_maju_saat_filter_nonaktif():
    worker = buat_worker(EntrySettings(profiles=["structure_break"], structure_level="both"))
    for bar in BARS:
        asyncio.run(worker._on_closed_candle(Candle(*bar, 1.0)))
    harapan = HeikinAshiTracker()
    for bar in BARS:
        harapan.observe(*bar)
    assert worker.strategy.ha_tracker.last == harapan.last
    assert worker.strategy.ha_tracker.streak("strong") == harapan.streak("strong")


def test_warmup_observe_setiap_candle_tanpa_on_bar(monkeypatch):
    worker = buat_worker(entry_ha_aktif())

    async def fake_fetch(public, symbol, timeframe, start, now, tf_seconds):
        return [
            {"time": t, "open": o, "high": h, "low": lo, "close": c, "volume": 1.0}
            for t, o, h, lo, c in BARS_LEBIH
        ]

    monkeypatch.setattr(loop_module, "fetch_candles_chunked", fake_fetch)
    dipanggil = []
    asli = worker.strategy.on_bar

    def on_bar_spy(*args, **kwargs):
        dipanggil.append(1)
        return asli(*args, **kwargs)

    worker.strategy.on_bar = on_bar_spy
    worker.public = SimpleNamespace()
    asyncio.run(worker.warmup())
    assert dipanggil == []
    harapan = HeikinAshiTracker()
    for bar in BARS_LEBIH:
        harapan.observe(*bar)
    assert worker.strategy.ha_tracker.last == harapan.last
    assert worker.strategy.ha_tracker.streak("strong") == harapan.streak("strong")
    assert worker.detector.last_time == BARS_LEBIH[-1][0]


def test_paket_strategy_tetap_tanpa_io_dan_tanpa_komentar():
    akar = Path(__file__).resolve().parent.parent.parent / "smcbot" / "strategy"
    terlarang = ("smcbot.exchange", "smcbot.store", "import asyncio", "open(")
    for path in sorted(akar.glob("*.py")):
        teks = path.read_text(encoding="utf-8")
        for pola in terlarang:
            assert pola not in teks, f"{path.name} memuat {pola}"
        for baris in teks.splitlines():
            assert not baris.strip().startswith("#"), f"{path.name}: {baris}"
