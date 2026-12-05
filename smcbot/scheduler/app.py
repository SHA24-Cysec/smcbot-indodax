import asyncio
import signal
import sys
import time
from pathlib import Path

from smcbot.events.logger import EventLogger
from smcbot.exchange.errors import ApiValidationError
from smcbot.exchange.pairs import PairRegistry
from smcbot.exchange.private import PrivateClient
from smcbot.exchange.public import PublicClient
from smcbot.exchange.pump import HasilScan, MetrikPump, PumpDetector
from smcbot.exchange.ratelimit import RateLimiter
from smcbot.execution.paper import PaperExecution
from smcbot.execution.reconcile import reconcile_startup
from smcbot.execution.watchdog import (
    Heartbeat,
    cancel_bot_orders,
    deadman_loop,
    watchdog_loop,
)
from smcbot.notify.telegram import TelegramNotifier
from smcbot.risk.kill_switch import KillSwitch
from smcbot.risk.limits import RiskLimits, day_key_wib
from smcbot.scheduler.loop import PairWorker
from smcbot.scheduler.state import BotState, EntrySlots
from smcbot.settings.loader import Credentials
from smcbot.settings.resolve import effective_pair_params, smc_engine_kwargs
from smcbot.settings.schema import AppSettings, PairSettings
from smcbot.smc.engine import SmcEngine
from smcbot.store.repository import Repository

PAPER_BALANCE_KEY = "paper_balance_idr"
START_WORKER_PER_SEC = 1.0
LIMITER_START_WORKER = "pump:start"


class BotApp:
    def __init__(
        self,
        settings: AppSettings,
        credentials: Credentials,
        repo: Repository,
        logger: EventLogger,
        data_root: Path,
        use_dashboard: bool = False,
    ):
        self.settings = settings
        self.credentials = credentials
        self.repo = repo
        self.logger = logger
        self.data_root = data_root
        self.use_dashboard = use_dashboard
        self.state = BotState(mode=settings.mode, started_at=time.time())
        self.kill_switch = KillSwitch()
        self.heartbeat = Heartbeat()
        self.stop_event = asyncio.Event()
        self.public = PublicClient()
        self.private = None
        self.execution = None
        self.notifier = None
        self.registry: PairRegistry | None = None
        self.limits: RiskLimits | None = None
        self.workers: dict[str, PairWorker] = {}
        self.pair_configs: dict[str, PairSettings] = {}
        self.worker_stops: dict[str, asyncio.Event] = {}
        self.worker_tasks: dict[str, asyncio.Task] = {}
        self.manual_pairs: set[str] = set()
        self.entry_slots = EntrySlots()
        self.pump: PumpDetector | None = None
        self._metrik_pump: dict[str, MetrikPump] = {}
        self._antrean_start: asyncio.Queue[str] = asyncio.Queue()
        self._antrean_isi: set[str] = set()
        self._limiter_start = RateLimiter()
        self._gain24_dilaporkan = False
        self._alasan_data_terakhir: tuple[tuple[str, str], ...] = ()
        self._hari_pnl = day_key_wib(int(self.state.started_at))

    def _pairs_aktif(self) -> list[str]:
        return sorted(self.workers)

    def _timeframe_default(self) -> str:
        if self.settings.scanner.enabled:
            return self.settings.scanner.timeframe
        return "15"

    def _buat_worker(self, pair_cfg: PairSettings) -> PairWorker:
        info = self.registry.validate_tradeable(pair_cfg.pair)
        params = effective_pair_params(self.settings, pair_cfg)
        engine = SmcEngine(**smc_engine_kwargs(self.settings.smc))
        worker = PairWorker(
            params=params,
            pair_info=info,
            smc_engine=engine,
            execution=self.execution,
            public_client=self.public,
            repo=self.repo,
            logger=self.logger,
            limits=self.limits,
            kill_switch=self.kill_switch,
            heartbeat=self.heartbeat,
            exec_settings=self.settings.execution,
            state=self.state,
            entry_slots=self.entry_slots,
            mode=self.settings.mode,
        )
        self.workers[pair_cfg.pair] = worker
        self.pair_configs[pair_cfg.pair] = pair_cfg
        self.worker_stops[pair_cfg.pair] = asyncio.Event()
        return worker

    def _mulai_worker(self, pair: str) -> None:
        worker = self.workers[pair]
        self.worker_tasks[pair] = asyncio.create_task(
            worker.run(self.worker_stops[pair]), name=f"worker-{pair}"
        )

    async def _hentikan_worker(self, pair: str, alasan: str) -> None:
        stop = self.worker_stops.get(pair)
        task = self.worker_tasks.get(pair)
        if stop is not None:
            stop.set()
        if task is not None:
            try:
                await asyncio.wait_for(task, timeout=90.0)
            except (TimeoutError, asyncio.CancelledError):
                task.cancel()
        self.workers.pop(pair, None)
        self.worker_stops.pop(pair, None)
        self.worker_tasks.pop(pair, None)
        self.heartbeat.remove(pair)
        masih_ada = any(r["pair"] == pair for r in self.repo.fetch_open_positions())
        if masih_ada:
            cfg = self.pair_configs.get(pair) or PairSettings(
                pair=pair, timeframe=self._timeframe_default()
            )
            self._buat_worker(cfg)
            self._mulai_worker(pair)
            self.logger.log(
                "SCAN",
                {"pair": pair, "aksi": "dipertahankan", "alasan": "posisi_masih_terbuka"},
                level="WARNING",
                pair=pair,
            )
            return
        self.state.pairs.pop(pair, None)
        self._metrik_pump.pop(pair, None)
        self.logger.log("SCAN", {"pair": pair, "aksi": "dilepas", "alasan": alasan}, pair=pair)

    async def _pilih_pair_awal(self) -> dict[str, PairSettings]:
        pair_cfgs: dict[str, PairSettings] = {
            p.pair: p for p in self.settings.pairs if p.enabled
        }
        self.manual_pairs = set(pair_cfgs)
        if self.settings.scanner.enabled:
            self.pump = PumpDetector(self.settings.scanner)
            self.logger.log(
                "SCAN",
                {
                    "aksi": "detektor_pump_aktif",
                    "jendela_menit": self.settings.scanner.pump_window_minutes,
                    "interval_detik": self.settings.scanner.scan_interval_seconds,
                    "min_gain_pct": self.settings.scanner.pump_min_gain_pct,
                    "min_volume_multiple": self.settings.scanner.pump_min_volume_multiple,
                    "max_gain_24j_pct": self.settings.scanner.pump_max_gain_24h_pct,
                    "min_volume_idr_24j": self.settings.scanner.min_volume_idr_24h,
                    "start_concurrency": self.settings.scanner.pump_start_concurrency,
                    "catatan": (
                        "warmup: belum ada deteksi sampai jendela terisi; jumlah pair "
                        "hasil deteksi tidak dibatasi, start worker dibatasi laju"
                    ),
                },
            )
        for row in self.repo.fetch_open_positions():
            pair = row["pair"]
            if pair not in pair_cfgs:
                pair_cfgs[pair] = PairSettings(pair=pair, timeframe=self._timeframe_default())
                self.logger.log(
                    "SCAN",
                    {"pair": pair, "aksi": "diadopsi", "alasan": "posisi_terbuka_di_db"},
                    pair=pair,
                )
        return pair_cfgs

    async def _build(self) -> None:
        raw_pairs = await self.public.pairs()
        increments = await self.public.price_increments()
        self.registry = PairRegistry.from_api(raw_pairs, increments)
        self.state.total_koin_bursa = self.registry.jumlah_pair_idr()
        if (
            self.settings.telegram.enabled
            and self.credentials.telegram_token
            and self.settings.telegram.chat_id
        ):
            self.notifier = TelegramNotifier(
                self.credentials.telegram_token, self.settings.telegram.chat_id
            )
        if self.settings.mode == "live":
            self.credentials.require_trading()
            self.private = PrivateClient(
                self.credentials.api_key,
                self.credentials.api_secret,
                recv_window_ms=self.settings.execution.recv_window_ms,
            )
            server_time = await self.public.server_time()
            self.private.set_time_offset_ms(server_time - int(time.time() * 1000))
            from smcbot.execution.live import LiveExecution

            self.execution = LiveExecution(
                self.private, self.public, self.settings.execution
            )
        else:
            stored = self.repo.fetch_meta(PAPER_BALANCE_KEY)
            self.execution = PaperExecution(
                self.public,
                self.settings.execution.paper,
                balance_idr=float(stored) if stored is not None else None,
            )
        self.limits = RiskLimits(self.settings.risk)
        if self.settings.risk.daily_loss_limit_pct is not None:
            import time as time_module

            pnl_hari_ini = self.limits.seed_from_closed_trades(
                self.repo.fetch_closed_trades(limit=500), int(time_module.time())
            )
            self.logger.log(
                "CONFIG",
                {
                    "info": "batas_rugi_harian_dimuat",
                    "pnl_hari_ini_wib": round(pnl_hari_ini),
                    "limit_pct": self.settings.risk.daily_loss_limit_pct,
                },
            )
        pair_cfgs = await self._pilih_pair_awal()
        for pair, cfg in sorted(pair_cfgs.items()):
            try:
                self._buat_worker(cfg)
            except Exception as exc:
                if pair in self.manual_pairs:
                    raise
                self.logger.log(
                    "API_ERROR",
                    {"pair_dilewati": pair, "error": str(exc)},
                    level="WARNING",
                    pair=pair,
                )
        if not self.workers:
            if self.settings.scanner.enabled and not self.manual_pairs:
                self.logger.log(
                    "SCAN",
                    {
                        "aksi": "menunggu_deteksi_pump",
                        "pair_aktif": 0,
                        "alasan": "scanner pump aktif tanpa pair manual",
                    },
                    level="WARNING",
                )
            else:
                raise ApiValidationError(
                    "tiada pair valid untuk dipantau setelah pemindaian"
                )
        if self.settings.mode == "live":
            report = await reconcile_startup(
                self.private, self.repo, self.logger, self._pairs_aktif()
            )
            self.state.balance_idr = report["balance_idr"]
        else:
            open_rows = self.repo.fetch_open_positions()
            for row in open_rows:
                try:
                    coin = self.registry.get(row["pair"]).traded_currency
                except ApiValidationError:
                    continue
                self.execution.coin_balances[coin] = (
                    self.execution.coin_balances.get(coin, 0.0) + float(row["quantity"])
                )
            self.logger.log(
                "RECONCILE",
                {"mode": "paper", "posisi_terbuka": len(open_rows)},
            )
            self.state.balance_idr = await self.execution.get_balance_idr()
        self.state.equity_idr = self.state.balance_idr

    def _install_signal_handlers(self) -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, self.request_stop)
        loop.add_signal_handler(signal.SIGUSR1, self._toggle_pause)
        loop.add_signal_handler(signal.SIGUSR2, self._request_flatten)

    def request_stop(self) -> None:
        self.stop_event.set()
        for stop in self.worker_stops.values():
            stop.set()

    def _toggle_pause(self) -> None:
        if self.kill_switch.state == "none":
            self.kill_switch.pause_entries()
        else:
            self.kill_switch.reset()
        self.state.kill_state = self.kill_switch.state
        self.logger.log("KILL_SWITCH", {"state": self.kill_switch.state}, level="WARNING")

    def _request_flatten(self) -> None:
        self.kill_switch.flatten_all()
        self.state.kill_state = self.kill_switch.state
        self.logger.log("KILL_SWITCH", {"state": "flatten_all"}, level="ERROR")

    def _reset_kill(self) -> None:
        self.kill_switch.reset()
        self.state.kill_state = self.kill_switch.state
        self.logger.log("KILL_SWITCH", {"state": "reset_ke_normal"}, level="WARNING")

    async def _equity_loop(self) -> None:
        while not self.stop_event.is_set():
            try:
                balance = await self.execution.get_balance_idr()
                position_value = 0.0
                for worker in list(self.workers.values()):
                    snapshot = worker.pair_state()
                    if snapshot.position_qty and snapshot.last_price:
                        position_value += snapshot.position_qty * snapshot.last_price
                self.state.balance_idr = balance
                self.state.equity_idr = balance + position_value
                self.state.push_equity(time.time(), self.state.equity_idr)
                self._reset_pnl_harian()
                self.repo.insert_equity_snapshot(
                    self.state.equity_idr, balance, position_value
                )
                if self.settings.mode == "paper":
                    self.repo.set_meta(PAPER_BALANCE_KEY, repr(self.execution.balance_idr))
            except Exception as exc:
                self.logger.log("API_ERROR", {"equity_loop": str(exc)}, level="WARNING")
            try:
                await asyncio.wait_for(self.stop_event.wait(), timeout=60.0)
            except TimeoutError:
                continue

    def _reset_pnl_harian(self) -> None:
        hari = day_key_wib(int(time.time()))
        if hari != self._hari_pnl:
            self._hari_pnl = hari
            self.state.pnl_today = 0.0

    def _tandai_koneksi_scan(self, ok: bool) -> None:
        if self.workers:
            return
        self.state.connected = ok

    def _pair_terlindungi(self) -> set[str]:
        terlindungi = set(self.manual_pairs)
        for pair in self.workers:
            snapshot = self.state.pairs.get(pair)
            if snapshot is not None and snapshot.position_qty:
                terlindungi.add(pair)
        return terlindungi

    def _catat_metrik(self, metrik: MetrikPump) -> None:
        snapshot = self.state.pair(metrik.pair)
        snapshot.pump_gain_pct = metrik.gain_window_pct
        snapshot.pump_volume_multiple = metrik.volume_multiple
        snapshot.change_24h_pct = metrik.gain_24h_pct

    def _antrekan_start(self, metrik: MetrikPump) -> None:
        if metrik.pair in self.workers or metrik.pair in self._antrean_isi:
            return
        self._antrean_isi.add(metrik.pair)
        self._metrik_pump[metrik.pair] = metrik
        self._antrean_start.put_nowait(metrik.pair)

    def _catat_dilewati(self, dilewati: list[dict]) -> None:
        ringkas = tuple(sorted({(str(d.get("alasan")), str(d.get("pair"))) for d in dilewati}))
        if ringkas == self._alasan_data_terakhir:
            return
        self._alasan_data_terakhir = ringkas
        self.logger.log(
            "SCAN",
            {
                "aksi": "data_tidak_valid_dilewati",
                "jumlah": len(dilewati),
                "contoh": dilewati[:10],
            },
            level="WARNING",
        )

    def _log_hasil_scan(self, hasil: HasilScan) -> None:
        if hasil.warmup_event_baru:
            self.logger.log(
                "SCAN",
                {
                    "aksi": "warmup_deteksi_pump",
                    "jendela_menit": self.settings.scanner.pump_window_minutes,
                    "alasan": "jendela snapshot belum terisi penuh",
                },
            )
        if hasil.warmup:
            return
        if hasil.dilewati:
            self._catat_dilewati(hasil.dilewati)
        if hasil.gain_24h_tidak_tersedia and not self._gain24_dilaporkan:
            self._gain24_dilaporkan = True
            self.logger.log(
                "SCAN",
                {
                    "aksi": "gain_24j_tidak_tersedia",
                    "pair": hasil.gain_24h_tidak_tersedia,
                    "catatan": "filter pump_max_gain_24h_pct dilewati untuk pair tanpa prices_24h",
                },
                level="WARNING",
            )
        for metrik in hasil.terdeteksi:
            self._antrekan_start(metrik)

    async def _start_worker_dari_antrean(self, pair: str) -> None:
        await self._limiter_start.acquire(LIMITER_START_WORKER, START_WORKER_PER_SEC, 1.0)
        try:
            cfg = PairSettings(pair=pair, timeframe=self.settings.scanner.timeframe)
            self._buat_worker(cfg)
            self._mulai_worker(pair)
            metrik = self._metrik_pump.get(pair)
            self.logger.log(
                "SCAN",
                {
                    "pair": pair,
                    "aksi": "ditambah",
                    "alasan": "pump_terdeteksi",
                    "gain_window_pct": None if metrik is None else round(metrik.gain_window_pct, 2),
                    "volume_multiple": None
                    if metrik is None
                    else round(metrik.volume_multiple, 2),
                    "vol_idr_24j": None if metrik is None else metrik.vol_idr_24h,
                    "gain_24h_pct": None
                    if metrik is None or metrik.gain_24h_pct is None
                    else round(metrik.gain_24h_pct, 2),
                },
                pair=pair,
            )
        except Exception as exc:
            self._metrik_pump.pop(pair, None)
            self.workers.pop(pair, None)
            self.pair_configs.pop(pair, None)
            self.worker_stops.pop(pair, None)
            self.logger.log(
                "API_ERROR",
                {"pair_dilewati": pair, "error": str(exc)},
                level="WARNING",
                pair=pair,
            )

    async def _worker_start_loop(self) -> None:
        while True:
            pair = await self._antrean_start.get()
            try:
                await self._start_worker_dari_antrean(pair)
            except Exception as exc:
                self.logger.log(
                    "API_ERROR",
                    {"start_worker": f"{type(exc).__name__}: {exc}", "pair": pair},
                    level="ERROR",
                    pair=pair,
                )
            finally:
                self._antrean_isi.discard(pair)
                self._antrean_start.task_done()

    async def _scanner_loop(self) -> None:
        scanner = self.settings.scanner
        interval = float(scanner.scan_interval_seconds)
        while not self.stop_event.is_set():
            try:
                await asyncio.wait_for(self.stop_event.wait(), timeout=interval)
                return
            except TimeoutError:
                pass
            try:
                tickers, prices_24h = await self.public.summaries_lengkap()
            except Exception as exc:
                self._tandai_koneksi_scan(False)
                self.logger.log("API_ERROR", {"scanner": str(exc)}, level="WARNING")
                continue
            self._tandai_koneksi_scan(True)
            if self.pump is None:
                continue
            try:
                hasil = self.pump.scan(
                    now=time.time(),
                    tickers=tickers,
                    prices_24h=prices_24h,
                    registry=self.registry,
                    dipantau={p for p in self.workers if p not in self.manual_pairs},
                    terlindungi=self._pair_terlindungi(),
                )
            except Exception as exc:
                self.logger.log(
                    "API_ERROR",
                    {"scanner_detektor": f"{type(exc).__name__}: {exc}"},
                    level="ERROR",
                )
                continue
            self._log_hasil_scan(hasil)
            for metrik in hasil.terdeteksi:
                self._catat_metrik(metrik)
            for metrik in hasil.dipertahankan.values():
                self._catat_metrik(metrik)
            for pair, alasan in hasil.dilepas:
                if pair in self.manual_pairs or pair not in self.workers:
                    continue
                await self._hentikan_worker(pair, alasan)

    async def _dashboard_task(self) -> None:
        try:
            from smcbot.dashboard.app import DashboardApp, DashboardControls

            controls = DashboardControls(
                on_pause_toggle=self._toggle_pause,
                on_kill_reset=self._reset_kill,
                on_flatten=self._request_flatten,
                on_quit=self.request_stop,
            )
            dashboard = DashboardApp(self.state, self.repo, controls)
            await dashboard.run_async()
        except Exception as exc:
            pesan = f"{type(exc).__name__}: {exc}"
            self.logger.log(
                "API_ERROR",
                {"dashboard_crash": pesan, "lanjut": "bot tetap jalan headless"},
                level="ERROR",
            )
            print(
                f"\nDashboard gagal dimulai: {pesan}\n"
                "Bot tetap berjalan headless. Tekan Ctrl+C untuk berhenti.\n"
                "Detail ada di data/<mode>/events.jsonl.",
                file=sys.stderr,
                flush=True,
            )

    async def run(self) -> int:
        if self.use_dashboard:
            self.logger.set_listener(self.state.push_event)
        print("Menghubungi bursa dan menyiapkan pair...", flush=True)
        try:
            await self._build()
        except Exception as exc:
            print(
                f"Gagal menyiapkan bot: {type(exc).__name__}: {exc}",
                file=sys.stderr,
                flush=True,
            )
            raise
        saldo = f"Rp{self.state.balance_idr:,.0f}".replace(",", ".")
        print(
            f"Siap: {len(self.workers)} pair aktif ({', '.join(self._pairs_aktif())}), "
            f"saldo awal {saldo}",
            flush=True,
        )
        if self.use_dashboard:
            print("Membuka dashboard, tekan ? untuk bantuan, q untuk berhenti...", flush=True)
        else:
            print("Berjalan headless. Tekan Ctrl+C untuk berhenti.", flush=True)
        self._install_signal_handlers()
        self.logger.log(
            "STARTUP",
            {
                "mode": self.settings.mode,
                "pairs": self._pairs_aktif(),
                "scanner": self.settings.scanner.enabled,
                "saldo_awal": self.state.balance_idr,
                "peringatan": "SL dikelola bot, bot mati berarti posisi tidak terlindungi",
            },
        )
        if self.notifier is not None:
            await self.notifier.send(
                f"smcbot {self.settings.mode.upper()} mulai, "
                f"pair: {', '.join(self._pairs_aktif())}"
            )
        for pair in self._pairs_aktif():
            self._mulai_worker(pair)
        tasks = [asyncio.create_task(self._equity_loop(), name="equity")]
        stale_after = max(
            self.settings.execution.candle_poll_interval_sec * 3,
            self.settings.execution.price_poll_interval_sec * 6,
            60.0,
        )
        tasks.append(
            asyncio.create_task(
                watchdog_loop(
                    self.heartbeat,
                    stale_after,
                    10.0,
                    self.logger,
                    self.stop_event,
                    self.notifier,
                ),
                name="watchdog",
            )
        )
        if self.settings.scanner.enabled:
            tasks.append(asyncio.create_task(self._scanner_loop(), name="scanner"))
            tasks.extend(
                asyncio.create_task(self._worker_start_loop(), name=f"start-worker-{i}")
                for i in range(self.settings.scanner.pump_start_concurrency)
            )
        if (
            self.settings.mode == "live"
            and self.settings.execution.deadman_switch_enabled
            and self.private is not None
        ):
            tasks.append(
                asyncio.create_task(
                    deadman_loop(
                        self.private,
                        self.heartbeat,
                        self.settings.execution.deadman_countdown_ms / 1000.0,
                        self.settings.execution.heartbeat_interval_sec,
                        self.logger,
                        self.stop_event,
                    ),
                    name="deadman",
                )
            )
        if self.use_dashboard:
            tasks.append(asyncio.create_task(self._dashboard_task(), name="dashboard"))
        await self.stop_event.wait()
        for stop in self.worker_stops.values():
            stop.set()
        semua = tasks + list(self.worker_tasks.values())
        for task in semua:
            task.cancel()
        await asyncio.gather(*semua, return_exceptions=True)
        if (
            self.settings.mode == "live"
            and self.settings.execution.deadman_switch_enabled
            and self.private is not None
        ):
            dibatalkan = await cancel_bot_orders(self.private, self.logger)
            self.logger.log(
                "DEADMAN",
                {
                    "aksi": "cancel_semua_order_bot",
                    "alasan": "stop_normal",
                    "dibatalkan": dibatalkan,
                },
                level="WARNING",
            )
        self.logger.log("SHUTDOWN", {"alasan": "berhenti_normal"})
        if self.notifier is not None:
            await self.notifier.send("smcbot berhenti")
            await self.notifier.close()
        await self.public.close()
        if self.private is not None:
            await self.private.close()
        return 0
