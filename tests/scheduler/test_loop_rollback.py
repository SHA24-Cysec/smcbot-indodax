import asyncio
from types import SimpleNamespace

import pytest

from smcbot.scheduler.loop import PairWorker
from smcbot.scheduler.state import PairState
from smcbot.settings.resolve import PairParams
from smcbot.settings.schema import EntrySettings, ExitSettings, StopSettings, TrailingSettings
from smcbot.smc.engine import SmcEngine
from smcbot.strategy.profiles import StrategyEngine

BARS = [
    (1_700_000_000 + i * 900, 10.0 + i * 0.1, 11.0 + i * 0.1, 9.5 + i * 0.1, 10.5 + i * 0.1)
    for i in range(6)
]


def buat_worker(fetch_rows, jatuh_pada=0) -> PairWorker:
    entry = EntrySettings(profiles=["structure_break"], structure_level="both")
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
    worker.info = SimpleNamespace(
        trade_fee_percent_taker=0.2, symbol="btcidr", id="btcidr"
    )
    worker.last_spread_pct = 0.0
    worker.limits = SimpleNamespace(
        settings=SimpleNamespace(max_spread_pct=None, min_depth_multiple=None)
    )
    worker.kill_switch = SimpleNamespace(entries_blocked=True)
    worker.logger = SimpleNamespace(log=lambda *args, **kwargs: None)
    worker.public = SimpleNamespace(
        candles=lambda symbol, timeframe, start, end: _candles(fetch_rows, start, end)
    )
    state = PairState(pair="btc_idr")
    worker.pair_state = lambda: state
    worker.rows = fetch_rows
    worker.jatuh_pada = jatuh_pada
    worker.panggilan = 0
    asli = worker._on_closed_candle

    async def dengan_gangguan(candle):
        if candle.time == jatuh_pada and worker.jatuh_pada is not None:
            await asli(candle)
            worker.jatuh_pada = None
            raise RuntimeError("insert DB gagal setelah engine.process_bar")
        await asli(candle)

    worker._on_closed_candle = dengan_gangguan
    return worker


async def _candles(rows, start, end):
    return [
        {"time": t, "open": o, "high": h, "low": lo, "close": c, "volume": 1.0}
        for t, o, h, lo, c in rows
        if start <= t <= end
    ]


def test_poll_candles_pulih_setelah_gagal_di_tengah_batch():
    worker = buat_worker(BARS, jatuh_pada=BARS[1][0])
    detector = type(worker.detector) if hasattr(worker, "detector") else None
    assert detector is None
    import smcbot.scheduler.loop as loop_module

    worker.detector = loop_module.CandleCloseDetector(900)
    worker.detector.last_time = BARS[0][0]
    with pytest.raises(RuntimeError):
        asyncio.run(worker._poll_candles())
    assert worker.detector.last_time == BARS[1][0]
    assert worker.engine.times == [BARS[1][0]]
    asyncio.run(worker._poll_candles())
    assert worker.engine.times == [row[0] for row in BARS[1:]]
    assert worker.detector.last_time == BARS[-1][0]


def test_poll_candles_rollback_penuh_jika_engine_belum_mengonsumsi():
    import smcbot.scheduler.loop as loop_module

    worker = buat_worker(BARS, jatuh_pada=None)
    worker.detector = loop_module.CandleCloseDetector(900)
    worker.detector.last_time = BARS[0][0]

    def gagal_total(candle):
        raise RuntimeError("gagal sebelum engine")

    async def async_gagal(candle):
        gagal_total(candle)

    worker._on_closed_candle = async_gagal
    with pytest.raises(RuntimeError):
        asyncio.run(worker._poll_candles())
    assert worker.detector.last_time == BARS[0][0]
    assert worker.engine.times == []
    worker._on_closed_candle = PairWorker._on_closed_candle.__get__(worker)
    asyncio.run(worker._poll_candles())
    assert worker.engine.times == [row[0] for row in BARS[1:]]


def test_warmup_pulih_setelah_gagal_di_tengah_batch(monkeypatch):
    import smcbot.scheduler.loop as loop_module

    worker = buat_worker(BARS, jatuh_pada=None)
    worker.detector = loop_module.CandleCloseDetector(900)

    async def fake_fetch(public, symbol, timeframe, start, now, tf_seconds):
        return [
            {"time": t, "open": o, "high": h, "low": lo, "close": c, "volume": 1.0}
            for t, o, h, lo, c in BARS
        ]

    monkeypatch.setattr(loop_module, "fetch_candles_chunked", fake_fetch)
    asli = worker.engine.process_bar
    gagal = {"sekali": True}

    def process_bar_gagal(*args):
        if args[0] == BARS[2][0] and gagal["sekali"]:
            gagal["sekali"] = False
            asli(*args)
            raise RuntimeError("insert sinyal gagal")
        return asli(*args)

    worker.engine.process_bar = process_bar_gagal
    with pytest.raises(RuntimeError):
        asyncio.run(worker.warmup())
    assert worker.detector.last_time == BARS[2][0]
    assert worker.engine.times == [row[0] for row in BARS[:3]]
    asyncio.run(worker.warmup())
    assert worker.engine.times == [row[0] for row in BARS]
    assert worker.detector.last_time == BARS[-1][0]


def test_rollback_tanpa_konsumsi_engine_kembali_ke_selesai():
    import smcbot.scheduler.loop as loop_module

    worker = buat_worker(BARS, jatuh_pada=None)
    worker.detector = loop_module.CandleCloseDetector(900)
    worker.detector.last_time = 100
    worker._rollback_detector(100, 5000)
    assert worker.detector.last_time == 100
    worker.engine.process_bar(*BARS[0], 1.0)
    worker._rollback_detector(100, BARS[0][0])
    assert worker.detector.last_time == BARS[0][0]
