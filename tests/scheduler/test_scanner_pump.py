import asyncio
from types import SimpleNamespace

import pytest

from smcbot.exchange.pairs import PairRegistry, parse_pair_info
from smcbot.exchange.ratelimit import RateLimiter
from smcbot.scheduler.app import BotApp
from smcbot.scheduler.state import BotState
from smcbot.settings.schema import AppSettings, PairSettings


def raw_pair(ticker_id, traded, base="idr"):
    coin = traded.upper()
    return {
        "id": ticker_id.replace("_", ""),
        "symbol": f"{coin}IDR",
        "ticker_id": ticker_id,
        "base_currency": base,
        "traded_currency": traded,
        "traded_currency_unit": coin,
        "price_round": 8,
        "volume_precision": 8,
        "price_precision": 1,
        "quantity_increment": 0.00000001,
        "trade_min_base_currency": 10000,
        "trade_min_traded_currency": 0.0001,
        "trade_fee_percent_taker": 0.2,
        "trade_fee_percent_maker": 0.1,
        "is_maintenance": 0,
        "is_market_suspended": 0,
    }


def registry():
    return PairRegistry(
        [
            parse_pair_info(raw_pair("btc_idr", "btc")),
            parse_pair_info(raw_pair("eth_idr", "eth")),
            parse_pair_info(raw_pair("usdt_idr", "usdt")),
        ]
    )


class LoggerPalsu:
    def __init__(self):
        self.records = []

    def log(self, event_type, payload=None, level="INFO", pair=None, position_id=None):
        self.records.append(
            {"event_type": event_type, "payload": payload or {}, "level": level, "pair": pair}
        )

    def aksi(self, nama):
        return [r for r in self.records if r["payload"].get("aksi") == nama]


def buat_app(manual=(), mulai_tercatat=None, scanner=None):
    settings = AppSettings(
        pairs=[PairSettings(pair=p, enabled=True) for p in manual],
        scanner=scanner or {"enabled": True, "min_volume_idr_24h": 0.0},
    )
    app = object.__new__(BotApp)
    app.settings = settings
    app.logger = LoggerPalsu()
    app.state = BotState()
    app.registry = registry()
    app.workers = {}
    app.pair_configs = {}
    app.worker_stops = {}
    app.worker_tasks = {}
    app.manual_pairs = set(manual)
    app.pump = None
    app._metrik_pump = {}
    app._antrean_start = asyncio.Queue()
    app._antrean_isi = set()
    app._limiter_start = RateLimiter()
    app._gain24_dilaporkan = False
    app._alasan_data_terakhir = ()
    app.mulai = mulai_tercatat if mulai_tercatat is not None else []

    def _buat_worker(cfg):
        app.workers[cfg.pair] = SimpleNamespace(pair=cfg.pair)
        app.pair_configs[cfg.pair] = cfg
        app.worker_stops[cfg.pair] = asyncio.Event()

    def _mulai_worker(pair):
        app.mulai.append(pair)

    async def _hentikan_worker(pair, alasan):
        app.workers.pop(pair, None)
        app.worker_stops.pop(pair, None)
        app.logger.log("SCAN", {"pair": pair, "aksi": "dilepas", "alasan": alasan}, pair=pair)

    app._buat_worker = _buat_worker
    app._mulai_worker = _mulai_worker
    app._hentikan_worker = _hentikan_worker
    return app


def metrik(pair, gain=10.0, vol=5.0):
    from smcbot.exchange.pump import MetrikPump

    return MetrikPump(
        pair=pair,
        last=100.0,
        gain_window_pct=gain,
        volume_multiple=vol,
        vol_idr_24h=2_000_000_000.0,
        gain_24h_pct=5.0,
    )


def test_pilih_pair_awal_tanpa_worker_pump(monkeypatch):
    app = buat_app()
    app.repo = SimpleNamespace(fetch_open_positions=lambda: [])
    hasil = asyncio.run(app._pilih_pair_awal())
    assert hasil == {}
    assert app.pump is not None
    assert app.logger.aksi("detektor_pump_aktif")


def test_antrean_start_dibatasi_concurrency():
    app = buat_app()
    terpilih = [metrik("btc_idr"), metrik("eth_idr"), metrik("usdt_idr")]

    async def skenario():
        for m in terpilih:
            app._antrekan_start(m)
            app._antrekan_start(m)
        assert app._antrean_start.qsize() == 3
        tasks = [asyncio.create_task(app._worker_start_loop()) for _ in range(2)]
        await asyncio.wait_for(app._antrean_start.join(), timeout=10)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    asyncio.run(skenario())
    assert sorted(app.mulai) == ["btc_idr", "eth_idr", "usdt_idr"]
    assert len(app.logger.aksi("ditambah")) == 3
    payload = app.logger.aksi("ditambah")[0]["payload"]
    assert payload["alasan"] == "pump_terdeteksi"
    assert payload["gain_window_pct"] == 10.0
    assert payload["volume_multiple"] == 5.0


def test_start_gagal_tidak_menyisakan_worker_setengah():
    app = buat_app()
    asli = app._buat_worker

    def gagal(cfg):
        if cfg.pair == "eth_idr":
            raise ValueError("pair tidak tradeable")
        asli(cfg)

    app._buat_worker = gagal

    async def skenario():
        app._antrekan_start(metrik("btc_idr"))
        app._antrekan_start(metrik("eth_idr"))
        task = asyncio.create_task(app._worker_start_loop())
        await asyncio.wait_for(app._antrean_start.join(), timeout=10)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(skenario())
    assert "eth_idr" not in app.workers
    assert "eth_idr" not in app.pair_configs
    assert "eth_idr" not in app.worker_stops
    assert "eth_idr" not in app._metrik_pump
    assert app.logger.records[-1]["payload"]["pair_dilewati"] == "eth_idr"


def test_pair_manual_dan_posisi_terbuka_terlindungi():
    app = buat_app(manual=("btc_idr",))
    app.workers["eth_idr"] = SimpleNamespace()
    app.state.pair("eth_idr").position_qty = 1.0
    terlindungi = app._pair_terlindungi()
    assert "btc_idr" in terlindungi
    assert "eth_idr" in terlindungi


def test_log_hasil_scan_mencatat_warmup_dan_data_invalid():
    from smcbot.exchange.pump import HasilScan

    app = buat_app()
    app._log_hasil_scan(HasilScan(warmup=True, warmup_event_baru=True))
    assert app.logger.aksi("warmup_deteksi_pump")
    app._log_hasil_scan(
        HasilScan(
            dilewati=[{"pair": "btc_idr", "alasan": "last_atau_vol_idr_tidak_valid"}],
            gain_24h_tidak_tersedia=3,
            warmup=False,
        )
    )
    assert app.logger.aksi("data_tidak_valid_dilewati")
    assert app.logger.aksi("gain_24j_tidak_tersedia")
    jumlah = len(app.logger.aksi("data_tidak_valid_dilewati"))
    app._log_hasil_scan(
        HasilScan(
            dilewati=[{"pair": "btc_idr", "alasan": "last_atau_vol_idr_tidak_valid"}],
            warmup=False,
        )
    )
    assert len(app.logger.aksi("data_tidak_valid_dilewati")) == jumlah


def test_pair_pump_masuk_dipantau_tidak_di_manual():
    app = buat_app(manual=("btc_idr",))
    app.workers = {"btc_idr": SimpleNamespace(), "eth_idr": SimpleNamespace()}
    dari_loop = {p for p in app.workers if p not in app.manual_pairs}
    assert dari_loop == {"eth_idr"}


@pytest.mark.parametrize("konfigurasi", [{"enabled": True}, {"enabled": False}])
def test_app_settings_tanpa_pair_manual(konfigurasi):
    if not konfigurasi["enabled"]:
        with pytest.raises(Exception):
            AppSettings(pairs=[], scanner=konfigurasi)
    else:
        assert AppSettings(pairs=[], scanner=konfigurasi).scanner.enabled


def test_koneksi_hijau_saat_scan_sukses_tanpa_worker():
    app = buat_app()
    app._tandai_koneksi_scan(True)
    assert app.state.connected is True
    app._tandai_koneksi_scan(False)
    assert app.state.connected is False


def test_koneksi_tidak_ditimpa_saat_ada_worker():
    app = buat_app()
    app.workers["btc_idr"] = SimpleNamespace()
    app.state.connected = False
    app._tandai_koneksi_scan(True)
    assert app.state.connected is False
