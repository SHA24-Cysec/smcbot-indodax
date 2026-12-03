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
from smcbot.exchange.scanner import pilih_pair_otomatis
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
        self.logger.log("SCAN", {"pair": pair, "aksi": "dilepas", "alasan": alasan}, pair=pair)

    async def _pilih_pair_awal(self) -> dict[str, PairSettings]:
        pair_cfgs: dict[str, PairSettings] = {
            p.pair: p for p in self.settings.pairs if p.enabled
        }
        self.manual_pairs = set(pair_cfgs)
        if self.settings.scanner.enabled:
            tickers = await self.public.summaries()
            terpilih = pilih_pair_otomatis(tickers, self.registry, self.settings.scanner)
            for pair, _vol in terpilih:
                if pair not in pair_cfgs:
                    pair_cfgs[pair] = PairSettings(
                        pair=pair, timeframe=self.settings.scanner.timeframe
                    )
            self.logger.log(
                "SCAN",
                {
                    "aksi": "pemindaian_awal",
                    "terpilih": [
                        {"pair": pair, "vol_idr_24j": vol} for pair, vol in terpilih
                    ],
                    "stablecoin_dikecualikan": self.settings.scanner.exclude_coins,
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
            raise ApiValidationError("tiada pair valid untuk dipantau setelah pemindaian")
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

    async def _scanner_loop(self) -> None:
        scanner = self.settings.scanner
        interval = scanner.refresh_minutes * 60.0
        while not self.stop_event.is_set():
            try:
                await asyncio.wait_for(self.stop_event.wait(), timeout=interval)
                return
            except TimeoutError:
                pass
            try:
                tickers = await self.public.summaries()
            except Exception as exc:
                self.logger.log("API_ERROR", {"scanner": str(exc)}, level="WARNING")
                continue
            terpilih = pilih_pair_otomatis(tickers, self.registry, scanner)
            target = {pair for pair, _ in terpilih}
            for pair, vol in terpilih:
                if pair in self.workers:
                    continue
                try:
                    cfg = PairSettings(pair=pair, timeframe=scanner.timeframe)
                    self._buat_worker(cfg)
                    self._mulai_worker(pair)
                    self.logger.log(
                        "SCAN",
                        {"pair": pair, "aksi": "ditambah", "vol_idr_24j": vol},
                        pair=pair,
                    )
                except Exception as exc:
                    self.logger.log(
                        "API_ERROR",
                        {"pair_dilewati": pair, "error": str(exc)},
                        level="WARNING",
                        pair=pair,
                    )
            dipertahankan = target | self.manual_pairs
            for pair in list(self.workers):
                if pair in dipertahankan:
                    continue
                snapshot = self.state.pairs.get(pair)
                if snapshot is not None and snapshot.position_qty:
                    continue
                await self._hentikan_worker(pair, "keluar_dari_top_volume")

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
