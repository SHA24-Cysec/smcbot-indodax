import asyncio
import hashlib
import signal
import sys
import time
from pathlib import Path

from smcbot.events.logger import EventLogger, SafetyLogger
from smcbot.exchange.errors import ApiValidationError
from smcbot.exchange.pairs import PairRegistry
from smcbot.exchange.private import PrivateClient
from smcbot.exchange.public import PublicClient
from smcbot.exchange.pump import HasilScan, MetrikPump
from smcbot.exchange.ratelimit import RateLimiter
from smcbot.exchange.watchlist_24h import Watchlist24hDetector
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
from smcbot.store.ownership import OwnershipLock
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
        self._account_owner = None
        self._background_tasks = []
        self._recovery_tasks = {}
        self._recovery_attempts = {}
        self.settings = settings
        self.credentials = credentials
        self.repo = repo
        self.logger = logger
        self.data_root = data_root
        self.use_dashboard = use_dashboard
        self.state = BotState(mode=settings.mode, started_at=time.time())
        self.kill_switch = KillSwitch(repo)
        self.logger = SafetyLogger(logger, self.kill_switch)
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
        self.pump: Watchlist24hDetector | None = None
        self._metrik_pump: dict[str, MetrikPump] = {}
        self._antrean_start: asyncio.Queue[str] = asyncio.Queue()
        self._antrean_isi: set[str] = set()
        self._limiter_start = RateLimiter()
        self._gain24_dilaporkan = False
        self._alasan_data_terakhir: tuple[tuple[str, str], ...] = ()
        self._hari_pnl = day_key_wib(int(self.state.started_at))

    def _buy_authorized(self):
        return not self.kill_switch.entries_blocked and not self.stop_event.is_set()

    def _pairs_aktif(self) -> list[str]:
        return sorted(self.workers)

    def _timeframe_default(self) -> str:
        if self.settings.scanner.enabled:
            return self.settings.scanner.timeframe
        return "15"

    def _buat_worker(self, pair_cfg: PairSettings) -> PairWorker:
        info = self.registry.validate_tradeable(pair_cfg.pair)
        params = effective_pair_params(self.settings, pair_cfg)
        engine = SmcEngine(**smc_engine_kwargs(self.settings.smc, params.timeframe))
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
        pending = self.repo.fetch_pending_orders()
        if any(row["pair"] == pair_cfg.pair for row in pending):
            worker.pending_client_order_id = "pending-recovery"
        self.workers[pair_cfg.pair] = worker
        self.pair_configs[pair_cfg.pair] = pair_cfg
        self.worker_stops[pair_cfg.pair] = asyncio.Event()
        return worker

    def _mulai_worker(self, pair: str) -> None:
        worker = self.workers[pair]
        self.heartbeat.beat(pair)
        self.worker_tasks[pair] = asyncio.create_task(
            worker.run(self.worker_stops[pair]), name=f"worker-{pair}"
        )
        self.worker_tasks[pair].add_done_callback(self._task_done)

    def _task_done(self, task):
        name = task.get_name()
        expected = self.stop_event.is_set() or (
            name.startswith("worker-")
            and self.worker_stops.get(name[7:]) is not None
            and self.worker_stops[name[7:]].is_set()
        )
        error = None if task.cancelled() else task.exception()
        if expected:
            return
        try:
            self.kill_switch.pause_entries()
        except Exception:
            self.state.connected = False
        self.logger.log("API_ERROR", {"task": name, "aksi": "task_berhenti_entry_diblokir",
                                      "failed": error is not None}, level="ERROR")
        if name.startswith("worker-") and hasattr(self, "_recovery_tasks"):
            pair = name[7:]
            if self.worker_tasks.get(pair) is not task:
                return
            running = self._recovery_tasks.get(pair)
            if running is None or running.done():
                recovery = asyncio.create_task(self._recover_worker(pair, task),
                                               name=f"recovery-{pair}")
                self._recovery_tasks[pair] = recovery
                self._background_tasks.append(recovery)
                recovery.add_done_callback(
                    lambda finished, pair=pair, failed=task: self._recovery_done(
                        pair, failed, finished
                    )
                )

    def _recovery_done(self, pair, failed, recovery):
        if not recovery.cancelled():
            recovery.exception()
        current = self.worker_tasks.get(pair)
        if (not self.stop_event.is_set() and current is not None
                and current is not failed and current.done()):
            self._task_done(current)

    async def _recover_worker(self, pair, failed_task):
        """Bounded replacement after completed task; never replace a still-running owner."""
        while not self.stop_event.is_set() and self._recovery_attempts.get(pair, 0) < 3:
            attempt = self._recovery_attempts.get(pair, 0) + 1
            self._recovery_attempts[pair] = attempt
            try:
                await asyncio.wait_for(self.stop_event.wait(), timeout=attempt * 0.5)
                return
            except TimeoutError:
                pass
            if (not failed_task.done() or self.worker_tasks.get(pair) is not failed_task
                    or self.worker_stops[pair].is_set()):
                return
            try:
                if self.settings.mode == "live":
                    info = self.registry.validate_tradeable(pair)
                    await asyncio.wait_for(self.execution.recover_pending(info), timeout=30)
                    known = {a["client_order_id"] for root in self.repo.fetch_pending_orders()
                             for a in self.repo.fetch_attempts(root["client_order_id"])}
                    report = await asyncio.wait_for(reconcile_startup(
                        self.private, self.repo, self.logger, [pair], known_client_ids=known
                    ), timeout=30)
                    if pair in report["quarantined_pairs"]:
                        raise ValueError("inventory mismatch memerlukan review")
                if (self.stop_event.is_set() or self.worker_stops[pair].is_set()
                        or self.worker_tasks.get(pair) is not failed_task):
                    return
                rows = [r for r in self.repo.fetch_open_positions() if r["pair"] == pair]
                if len(rows) > 1:
                    raise ValueError("multiple positions require review")
                previous = self.workers[pair]
                replacement = self._buat_worker(self.pair_configs[pair])
                replacement.adopt_open_positions()
                old = previous.tracker
                if old is not None and replacement.tracker is not None:
                    if old.position.position_id == replacement.tracker.position.position_id:
                        replacement.tracker.position.highest_close = old.position.highest_close
                        replacement.tracker.position.bars_held = old.position.bars_held
                if self.stop_event.is_set():
                    return
                await asyncio.wait_for(replacement._poll_price(), timeout=30)
                if self.stop_event.is_set():
                    return
                self._mulai_worker(pair)
                self.logger.log("RECONCILE", {"pair": pair, "aksi": "worker_recovered",
                                             "attempt": attempt}, level="WARNING", pair=pair)
                return
            except asyncio.CancelledError:
                raise
            except Exception:
                self.logger.log("API_ERROR", {"pair": pair, "aksi": "recovery_failed",
                                              "attempt": attempt}, level="ERROR", pair=pair)
        self.logger.log("API_ERROR", {"pair": pair, "aksi": "recovery_exhausted_manual_review"},
                        level="ERROR", pair=pair)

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
            self.pump = Watchlist24hDetector(self.settings.scanner)
            self.logger.log(
                "SCAN",
                {
                    "aksi": "seleksi_watchlist_24h_aktif",
                    "basis": "24h",
                    "interval_detik": self.settings.scanner.scan_interval_seconds,
                    "min_gain_pct": self.settings.scanner.pump_min_gain_pct,
                    "min_volume_idr_24h": self.settings.scanner.min_volume_idr_24h,
                    "max_gain_24j_pct": self.settings.scanner.pump_max_gain_24h_pct,
                    "min_volume_idr_24j": self.settings.scanner.min_volume_idr_24h,
                    "start_concurrency": self.settings.scanner.pump_start_concurrency,
                    "catatan": (
                        "seleksi 24h tanpa warmup snapshot lokal; kandidat bukan sinyal buy; "
                        "kapasitas dan laju start worker tetap dibatasi"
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
        if self.settings.mode == "live" and self._account_owner is None:
            self.credentials.require_trading()
            identity = hashlib.sha256(self.credentials.api_key.encode()).hexdigest()
            self._account_owner = OwnershipLock(
                Path.home() / ".smcbot-owners" / f"{identity}.lock"
            )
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
                buy_authorizer=self._buy_authorized,
            )
            server_time = await self.public.server_time()
            self.private.set_time_offset_ms(server_time - int(time.time() * 1000))
            from smcbot.execution.live import LiveExecution

            self.execution = LiveExecution(
                self.private, self.public, self.settings.execution, repository=self.repo,
                buy_authorizer=self._buy_authorized,
            )
        else:
            stored = self.repo.fetch_meta(PAPER_BALANCE_KEY)
            self.execution = PaperExecution(
                self.public,
                self.settings.execution.paper,
                balance_idr=float(stored) if stored is not None else None,
            )
        self.limits = RiskLimits(self.settings.risk, self.repo)
        self.limits.restore_cooldown_from_events(self.repo.fetch_realized_events())
        if self.settings.risk.daily_loss_limit_pct is not None:
            import time as time_module

            pnl_hari_ini = self.limits.seed_from_closed_trades(
                self.repo.fetch_realized_events(), int(time_module.time())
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
                        "aksi": "menunggu_scan_24h",
                        "pair_aktif": 0,
                        "alasan": "watchlist 24h aktif tanpa pair manual",
                    },
                    level="WARNING",
                )
            else:
                raise ApiValidationError(
                    "tiada pair valid untuk dipantau setelah pemindaian"
                )
        if self.settings.mode == "live":
            for pair in sorted({row["pair"] for row in self.repo.fetch_pending_orders()}):
                await self.execution.recover_pending(self.registry.get(pair))
            recovery_pairs = {row["pair"] for row in self.repo.fetch_open_positions()}
            recovery_pairs.update(row["pair"] for row in self.repo.fetch_pending_orders())
            for pair in sorted(recovery_pairs - self.workers.keys()):
                self._buat_worker(PairSettings(pair=pair, timeframe=self._timeframe_default()))
            report = await reconcile_startup(
                self.private, self.repo, self.logger, self._pairs_aktif(),
                known_client_ids={attempt["client_order_id"]
                                  for row in self.repo.fetch_pending_orders()
                                  for attempt in self.repo.fetch_attempts(row["client_order_id"])},
            )
            pending = self.repo.fetch_pending_orders()
            blocked_pairs = set(report["quarantined_pairs"]) | {row["pair"] for row in pending}
            if (report["entries_blocked"] or pending
                    or self.repo.fetch_meta("recovery_review_required")):
                self.kill_switch.pause_entries()
                self.state.kill_state = self.kill_switch.state
                self.logger.log("RECONCILE", {
                    "aksi": "recovery_review_required", "pending_orders": len(pending),
                    "pairs": sorted(blocked_pairs),
                }, level="ERROR")
            for worker in self.workers.values():
                worker.pending_client_order_id = None
            for pair in blocked_pairs:
                if pair in self.workers:
                    self.workers[pair].pending_client_order_id = (
                        "startup-quarantine" if pair in report["quarantined_pairs"]
                        else "pending-recovery"
                    )
                self.entry_slots.isi(pair, sum(float(row["quote_amount"] or 0)
                                              for row in pending if row["pair"] == pair))
            events = self.repo.fetch_realized_events()
            self.state.pnl_today = self.limits.seed_from_closed_trades(events, int(time.time()))
            self.state.pnl_total = sum(float(row["realized_pnl"]) for row in events)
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
            self._reset_kill()
        self.state.kill_state = self.kill_switch.state
        self.logger.log("KILL_SWITCH", {"state": self.kill_switch.state}, level="WARNING")

    def _request_flatten(self) -> None:
        self.kill_switch.flatten_all()
        self.state.kill_state = self.kill_switch.state
        self.logger.log("KILL_SWITCH", {"state": "flatten_all"}, level="ERROR")

    def _reset_kill(self) -> None:
        unhealthy = any(task.done() for task in self.worker_tasks.values())
        recovering = any(not task.done() for task in self._recovery_tasks.values())
        if unhealthy or recovering or self.logger.failed:
            self.logger.log("KILL_SWITCH", {"aksi": "reset_ditolak_operational_fault"},
                            level="ERROR")
            return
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
                events = self.repo.fetch_realized_events()
                self.state.pnl_today = self.limits.seed_from_closed_trades(events, int(time.time()))
                self.state.pnl_total = sum(float(row["realized_pnl"]) for row in events)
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
        for pair, worker in self.workers.items():
            if getattr(worker, "pending_client_order_id", None):
                terlindungi.add(pair)
            snapshot = self.state.pairs.get(pair)
            if snapshot is not None and snapshot.position_qty:
                terlindungi.add(pair)
        return terlindungi

    def _catat_metrik(self, metrik: MetrikPump) -> None:
        if metrik.pair not in self.workers and metrik.pair not in self._antrean_isi:
            return
        snapshot = self.state.pair(metrik.pair)
        snapshot.pump_gain_pct = metrik.gain_24h_pct
        snapshot.volume_idr_24h = metrik.vol_idr_24h
        snapshot.pump_volume_multiple = metrik.volume_multiple
        snapshot.change_24h_pct = metrik.gain_24h_pct

    def _antrekan_start(self, metrik: MetrikPump) -> None:
        if metrik.pair in self.workers or metrik.pair in self._antrean_isi:
            return
        if len(self.workers) + len(self._antrean_isi) >= self.settings.scanner.max_active_pairs:
            self.logger.log("SCAN", {"pair": metrik.pair, "aksi": "capacity_rejected"},
                            level="WARNING", pair=metrik.pair)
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
                    "basis": "24h",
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
                    "catatan": "pair tanpa harga acuan 24h valid tidak menjadi kandidat",
                },
                level="WARNING",
            )
        self.logger.log("SCAN", {"aksi": "hasil_watchlist_24h",
                                 "kandidat_baru": len(hasil.terdeteksi),
                                 "dipertahankan": len(hasil.dipertahankan),
                                 "dilepas": len(hasil.dilepas),
                                 "data_invalid": len(hasil.dilewati),
                                 "min_gain_24h_pct": self.settings.scanner.pump_min_gain_pct,
                                 "max_gain_24h_pct": self.settings.scanner.pump_max_gain_24h_pct})
        for metrik in hasil.terdeteksi:
            self._antrekan_start(metrik)

    async def _start_worker_dari_antrean(self, pair: str) -> None:
        await self._limiter_start.acquire(LIMITER_START_WORKER, START_WORKER_PER_SEC, 1.0)
        try:
            if pair in self.workers:
                return
            if len(self.workers) >= self.settings.scanner.max_active_pairs:
                self._metrik_pump.pop(pair, None)
                return
            cfg = PairSettings(pair=pair, timeframe=self.settings.scanner.timeframe)
            self._buat_worker(cfg)
            self._mulai_worker(pair)
            metrik = self._metrik_pump.get(pair)
            self.logger.log(
                "SCAN",
                {
                    "pair": pair,
                    "aksi": "ditambah",
                    "alasan": "watchlist_24h_lolos",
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
        first = True
        while not self.stop_event.is_set():
            if not first:
                try:
                    await asyncio.wait_for(self.stop_event.wait(), timeout=interval)
                    return
                except TimeoutError:
                    pass
            first = False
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
        try:
            return await self._run_owned()
        finally:
            self.request_stop()
            active = list(self.worker_tasks.values()) + self._background_tasks
            for task in active:
                task.cancel()
            if active:
                await asyncio.gather(*active, return_exceptions=True)
            clients = [self.public, self.private, self.notifier]
            await asyncio.gather(*(client.close() for client in clients if client is not None),
                                 return_exceptions=True)
            if self._account_owner is not None:
                self._account_owner.close()
                self._account_owner = None

    async def _run_owned(self) -> int:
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
        tasks = self._background_tasks
        tasks.append(asyncio.create_task(self._equity_loop(), name="equity"))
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
                    kill_switch=self.kill_switch,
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
                        kill_switch=self.kill_switch,
                        repository=self.repo,
                    ),
                    name="deadman",
                )
            )
        if self.use_dashboard:
            tasks.append(asyncio.create_task(self._dashboard_task(), name="dashboard"))
        for task in tasks:
            task.add_done_callback(self._task_done)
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
            known = {attempt["client_order_id"] for root in self.repo.fetch_pending_orders()
                     for attempt in self.repo.fetch_attempts(root["client_order_id"])}
            dibatalkan = await cancel_bot_orders(
                self.private, self.logger, known_client_ids=known, strict=True
            )
            self.logger.log(
                "DEADMAN",
                {
                    "aksi": "cancel_semua_order_bot",
                    "alasan": "stop_normal",
                    "cancel_requests": dibatalkan,
                    "status": "unconfirmed_reconcile_on_restart",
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
