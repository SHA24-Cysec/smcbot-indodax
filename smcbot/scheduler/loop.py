import asyncio
import contextlib
import math
import time
import uuid

from smcbot.exchange.candles import fetch_candles_chunked
from smcbot.exchange.resilience import CircuitBreaker, is_transient, with_retry
from smcbot.execution.model import STATUS_FILLED, STATUS_PARTIAL
from smcbot.positions.manager import EXIT_MANUAL, Position, PositionTracker
from smcbot.risk.sizing import SizingRejected, compute_position_size
from smcbot.settings.resolve import PairParams, tf_to_seconds
from smcbot.strategy.model import Candle, CostContext
from smcbot.strategy.profiles import StrategyEngine

WARMUP_BARS = 300
WARMUP_RETRY_SEC = 30.0
SAFETY_IO_TIMEOUT_SEC = 30.0


def entry_authorized(worker):
    kill = getattr(worker, "kill_switch", None)
    stop = getattr(worker, "_stop_event", None)
    return not ((kill is not None and kill.entries_blocked)
                or (stop is not None and stop.is_set()))


class CandleCloseDetector:
    def __init__(self, tf_seconds: int):
        self._tf = tf_seconds
        self.last_time: int | None = None

    def extract_closed(self, rows: list[dict], now: int) -> list[dict]:
        closed = []
        for row in rows:
            bar_time = row["time"]
            if self.last_time is not None and bar_time <= self.last_time:
                continue
            if bar_time + self._tf > now:
                continue
            closed.append(row)
            self.last_time = bar_time
        return closed


class PairWorker:
    def __init__(
        self,
        params: PairParams,
        pair_info,
        smc_engine,
        execution,
        public_client,
        repo,
        logger,
        limits,
        kill_switch,
        heartbeat,
        exec_settings,
        state,
        entry_slots,
        mode: str,
    ):
        self.params = params
        self.info = pair_info
        self.engine = smc_engine
        self.execution = execution
        self.public = public_client
        self.repo = repo
        self.logger = logger
        self.limits = limits
        self.kill_switch = kill_switch
        self.heartbeat = heartbeat
        self.exec_settings = exec_settings
        self.state = state
        self.entry_slots = entry_slots
        self.mode = mode
        self.strategy = StrategyEngine(params.entry, params.stop)
        self.tf_seconds = tf_to_seconds(params.timeframe)
        self.detector = CandleCloseDetector(self.tf_seconds)
        self.breaker = CircuitBreaker()
        self.tracker: PositionTracker | None = None
        self.pending_client_order_id: str | None = None
        self.entry_order_pk: int | None = None
        self.entry_cost_quote = 0.0
        self.last_spread_pct = 0.0
        self._trade_seq = 0

    def _rollback_detector(self, selesai: int | None, bar_time: int) -> None:
        """Kembalikan detector hanya ke bar yang SUDAH dikonsumsi engine.

        Kegagalan SETELAH `engine.process_bar` sukses (mis. insert DB gagal)
        membuat engine sudah memuat bar tersebut. Rollback ke sebelum batch
        akan mengirim bar yang sama lagi sehingga engine menolak (bar_time
        harus naik monoton) dan worker macet permanen. Di sini detector
        dikembalikan ke bar yang gagal agar poll berikutnya melanjutkan dari
        bar sesudahnya; sisa proses bar yang gagal (sinyal/entry) dilewati.
        """
        if self.engine.times and self.engine.times[-1] >= bar_time:
            self.detector.last_time = bar_time
        else:
            self.detector.last_time = selesai

    def pair_state(self):
        return self.state.pair(self.params.pair)

    async def warmup(self) -> None:
        now = int(time.time())
        start = now - (WARMUP_BARS + 5) * self.tf_seconds
        rows = await fetch_candles_chunked(
            self.public, self.info.symbol, self.params.timeframe, start, now, self.tf_seconds
        )
        selesai = self.detector.last_time
        closed = self.detector.extract_closed(rows, now)
        for row in closed:
            try:
                self.engine.process_bar(
                    row["time"],
                    row["open"],
                    row["high"],
                    row["low"],
                    row["close"],
                    row["volume"],
                )
                self.strategy.observe(
                    row["time"],
                    row["open"],
                    row["high"],
                    row["low"],
                    row["close"],
                )
            except Exception:
                self._rollback_detector(selesai, row["time"])
                raise
            selesai = row["time"]
        minimum = max(self.engine.swing_length, 200) + 10
        if self.engine.bar_count < minimum:
            self.logger.log(
                "STARTUP",
                {
                    "pair": self.params.pair,
                    "peringatan": "data warmup kurang",
                    "bars": self.engine.bar_count,
                    "minimum": minimum,
                },
                level="WARNING",
                pair=self.params.pair,
            )
        self.pair_state().status = "aktif"
        self.pair_state().timeframe = self.params.timeframe
        self.pair_state().risk_pct = self.params.risk_pct

    def _restore_position(self, row) -> None:
        previous = self.tracker
        position = Position(
            position_id=row["position_id"],
            pair=row["pair"],
            entry_price=float(row["entry_price"]),
            quantity=float(row["quantity"]),
            stop_price=float(row["current_sl"]),
            initial_stop=float(row["initial_sl"]),
            opened_at=0,
            fee_buy_pct=self.info.trade_fee_percent_taker,
            fee_sell_pct=self.info.trade_fee_percent_taker,
        )
        position.trailing_active = bool(row["trailing_active"])
        self.entry_cost_quote = float(row["quote_spent"] or 0.0)
        self.tracker = PositionTracker(position, self.params.trailing, self.params.exit)
        if previous is not None and previous.position.position_id == position.position_id:
            position.highest_close = previous.position.highest_close
            position.bars_held = previous.position.bars_held
        snapshot = self.pair_state()
        snapshot.position_id = position.position_id
        snapshot.position_entry = position.entry_price
        snapshot.position_sl = position.stop_price
        snapshot.position_qty = position.quantity
        snapshot.trailing_active = position.trailing_active

    def adopt_open_positions(self) -> None:
        kandidat = [
            row for row in self.repo.fetch_open_positions() if row["pair"] == self.params.pair
        ]
        if not kandidat:
            return
        self._restore_position(kandidat[0])
        if len(kandidat) > 1:
            self.logger.log(
                "RECONCILE",
                {
                    "aksi": "posisi_ganda_tidak_diadopsi",
                    "diadopsi": kandidat[0]["position_id"],
                    "lainnya": [row["position_id"] for row in kandidat[1:]],
                },
                level="ERROR",
                pair=self.params.pair,
            )

    async def run(self, stop_event: asyncio.Event) -> None:
        self._stop_event = stop_event
        try:
            await self._run_loop(stop_event)
        finally:
            tasks = list(getattr(self, "_safety_tasks", {}).values())
            for task in tasks:
                task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)

    async def _run_loop(self, stop_event: asyncio.Event) -> None:
        self.adopt_open_positions()
        while not stop_event.is_set():
            try:
                await self.warmup()
                break
            except Exception as exc:
                self.logger.log(
                    "API_ERROR",
                    {"error": str(exc), "worker": self.params.pair, "tahap": "warmup"},
                    level="ERROR",
                    pair=self.params.pair,
                )
                with contextlib.suppress(Exception):
                    await self._poll_price()
                self.heartbeat.beat(self.params.pair)
                await self._sleep(stop_event, WARMUP_RETRY_SEC)
        next_tick = 0.0
        next_candle = 0.0
        while not stop_event.is_set():
            now = time.time()
            try:
                if self.breaker.is_open():
                    await self._sleep(stop_event, min(5.0, self.breaker.remaining() + 0.1))
                    continue
                if now >= next_tick:
                    next_tick = now + self.exec_settings.price_poll_interval_sec
                    await with_retry(self._poll_price, attempts=2)
                if now >= next_candle:
                    next_candle = now + self.exec_settings.candle_poll_interval_sec
                    await with_retry(self._poll_candles, attempts=2)
                self.breaker.record_success()
                self.state.connected = True
            except Exception as exc:
                opened = self.breaker.record_failure()
                level = "ERROR" if not is_transient(exc) else "WARNING"
                self.logger.log(
                    "API_ERROR",
                    {"error": str(exc), "worker": self.params.pair},
                    level=level,
                    pair=self.params.pair,
                )
                if opened:
                    self.logger.log(
                        "CIRCUIT_OPEN",
                        {"pair": self.params.pair, "failures": self.breaker.failures},
                        level="ERROR",
                        pair=self.params.pair,
                    )
            self.heartbeat.beat(self.params.pair)
            await self._sleep(stop_event, 0.5)

    @staticmethod
    async def _sleep(stop_event: asyncio.Event, seconds: float) -> None:
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=seconds)
        except TimeoutError:
            pass

    def _safety_fault(self, operation, exc):
        try:
            self.kill_switch.pause_entries()
        except Exception:
            self.state.connected = False
        self.logger.log("API_ERROR", {"operation": operation,
                                      "error_type": type(exc).__name__,
                                      "aksi": "entries_paused_price_monitor_continues"},
                        level="ERROR", pair=self.params.pair)

    async def _background_step(self, name, operation):
        if not hasattr(self, "_safety_tasks"):
            self._safety_tasks, self._safety_retry_at, self._safety_failures = {}, {}, {}
        tasks = self._safety_tasks
        task = tasks.get(name)
        if task is None:
            if time.monotonic() < self._safety_retry_at.get(name, 0):
                return False
            async def bounded():
                async with asyncio.timeout(SAFETY_IO_TIMEOUT_SEC):
                    await operation()
            tasks[name] = task = asyncio.create_task(bounded(), name=f"{name}-{self.params.pair}")
            await asyncio.sleep(0)
        if not task.done():
            return False
        tasks.pop(name, None)
        if task.cancelled():
            self._safety_fault(name, RuntimeError("background operation cancelled; status unknown"))
            return False
        try:
            task.result()
        except Exception as exc:
            failures = self._safety_failures.get(name, 0) + 1
            self._safety_failures[name] = failures
            self._safety_retry_at[name] = time.monotonic() + min(30, 2 ** min(failures, 5))
            self._safety_fault(name, exc)
            return False
        self._safety_failures[name] = 0
        return True

    async def _poll_price(self) -> None:
        if getattr(self, "pending_client_order_id", None) and self.mode == "live":
            reconciled = await self._background_step(
                "recovery", lambda: self.execution.recover_pending(self.info)
            )
            try:
                pending = [row for row in self.repo.fetch_pending_orders()
                           if row["pair"] == self.params.pair]
                self._refresh_recovered_inventory()
                events = self.repo.fetch_realized_events()
                self.state.pnl_today = self.limits.seed_from_closed_trades(events, int(time.time()))
                self.state.pnl_total = sum(float(row["realized_pnl"]) for row in events)
                if (reconciled and not pending
                        and self.pending_client_order_id != "startup-quarantine"):
                    self.pending_client_order_id = None
                    self.entry_slots.lepas(self.params.pair)
            except Exception as exc:
                self._safety_fault("inventory_refresh", exc)
        start = time.monotonic()
        ticker = await self.public.ticker(self.info.id)
        self.state.api_latency_ms = (time.monotonic() - start) * 1000
        last = float(ticker.get("last", 0.0))
        if last <= 0 or not math.isfinite(last):
            return
        snapshot = self.pair_state()
        snapshot.last_price = last
        buy = float(ticker.get("buy", 0.0))
        sell = float(ticker.get("sell", 0.0))
        if buy > 0 and sell > 0 and sell >= buy:
            self.last_spread_pct = (sell - buy) / sell * 100
            snapshot.spread_pct = self.last_spread_pct
        if self.tracker is not None and not self.tracker.closed:
            requested = self.repo.fetch_exit_request(self.tracker.position.position_id)
            if requested is not None:
                await self._exit_position(last, requested["reason"], "persistent_exit_request")
                return
            if self.kill_switch.flatten_requested:
                await self._exit_position(last, EXIT_MANUAL, "kill_switch")
                return
            for action in self.tracker.on_price(last):
                await self._handle_action(action, last)

    async def _poll_candles(self) -> None:
        now = int(time.time())
        last_known = self.detector.last_time or (now - 5 * self.tf_seconds)
        rows = await self.public.candles(
            self.info.symbol,
            self.params.timeframe,
            last_known + 1,
            now,
        )
        selesai = self.detector.last_time
        for row in self.detector.extract_closed(rows, now):
            candle = Candle(
                row["time"], row["open"], row["high"], row["low"], row["close"], row["volume"]
            )
            try:
                await self._on_closed_candle(candle)
            except Exception:
                self._rollback_detector(selesai, row["time"])
                raise
            selesai = row["time"]

    async def _on_closed_candle(self, candle: Candle) -> None:
        update = self.engine.process_bar(
            candle.time, candle.open, candle.high, candle.low, candle.close, candle.volume
        )
        self.strategy.observe(
            candle.time, candle.open, candle.high, candle.low, candle.close
        )
        snapshot = self.pair_state()
        snapshot.last_candle_time = candle.time
        snapshot.swing_bias = update.swing_bias
        snapshot.internal_bias = update.internal_bias
        for break_event in update.structure_breaks:
            self.repo.insert_signal(
                self.params.pair,
                self.params.timeframe,
                candle.time,
                f"{break_event.scope}_{break_event.tag}",
                {"direction": break_event.direction, "level": break_event.level},
            )
        if self.tracker is not None and not self.tracker.closed:
            structure_low = self.engine.internal_low.current_level
            if math.isnan(structure_low):
                structure_low = self.engine.swing_low.current_level
            actions = self.tracker.on_smc_update(update, candle.close)
            if not self.tracker.closed:
                actions += self.tracker.on_bar_close(
                    candle.close, structure_low, self.engine.atr_value
                )
            for action in actions:
                await self._handle_action(action, candle.close)
            return
        if self.kill_switch.entries_blocked:
            return
        cost = CostContext(
            fee_buy_pct=self.info.trade_fee_percent_taker,
            fee_sell_pct=self.info.trade_fee_percent_taker,
            spread_pct=self.last_spread_pct,
        )
        signal = self.strategy.on_bar(update, candle, self.engine, cost)
        if signal is None:
            if self.strategy.last_rejections:
                self.logger.log(
                    "RISK_BLOCK",
                    {"alasan": self.strategy.last_rejections},
                    level="DEBUG",
                    pair=self.params.pair,
                )
            return
        snapshot.last_signal = signal.profile
        self.logger.log(
            "SIGNAL",
            {
                "profile": signal.profile,
                "entry": signal.entry_price,
                "stop": signal.stop_price,
                "sumber_stop": signal.stop_source,
            },
            pair=self.params.pair,
        )
        await self._open_position(signal)

    async def _lolos_guard_entry(self, order_value_idr: float) -> bool:
        """Guard spread & likuiditas orderbook sebelum entry.

        Konservatif terhadap modal: jika depth gagal diambil atau rusak,
        entry dibatalkan (melewatkan trade lebih murah daripada entry
        buta di orderbook yang tidak diketahui).
        """
        risk = self.limits.settings
        if risk.max_spread_pct is None and risk.min_depth_multiple is None:
            return True
        from smcbot.risk.guards import DepthInvalid, periksa_guard_entry

        try:
            depth = await self.public.depth(self.info.symbol)
            hasil = periksa_guard_entry(depth, order_value_idr, risk)
        except DepthInvalid as exc:
            self.logger.log(
                "RISK_BLOCK",
                {"alasan": "guard_depth_rusak", "error": str(exc)},
                level="WARNING",
                pair=self.params.pair,
            )
            return False
        except Exception as exc:
            self.logger.log(
                "RISK_BLOCK",
                {"alasan": "guard_depth_gagal", "error": str(exc)},
                level="WARNING",
                pair=self.params.pair,
            )
            return False
        if not hasil.lolos:
            payload = {"alasan": hasil.alasan, "spread_pct": round(hasil.spread_pct, 3)}
            if hasil.likuiditas_idr is not None:
                payload["likuiditas_idr"] = round(hasil.likuiditas_idr)
                payload["kebutuhan_idr"] = round(hasil.kebutuhan_idr)
            self.logger.log("RISK_BLOCK", payload, level="INFO", pair=self.params.pair)
            return False
        return True

    async def _open_position(self, signal) -> None:
        if getattr(self, "pending_client_order_id", None) or not entry_authorized(self):
            return
        slots = self.entry_slots
        async with slots.lock:
            balance = await self.execution.get_balance_idr()
            if not entry_authorized(self):
                return
            open_rows = self.repo.fetch_open_positions()
            open_summary = [
                (row["pair"], float(row["quantity"]) * float(row["entry_price"]))
                for row in open_rows
            ]
            reservations = dict(slots.ringkas())
            persisted = {}
            for order in self.repo.fetch_pending_orders():
                if order["side"] != "buy":
                    continue
                value = order["quote_amount"]
                if value is None:
                    value = float(order["quantity"] or 0) * float(order["price"] or 0)
                value = float(value)
                if not math.isfinite(value) or value <= 0:
                    self.logger.log("RISK_BLOCK", {"alasan": "pending_budget_unknown"},
                                    pair=self.params.pair)
                    return
                persisted[order["pair"]] = persisted.get(order["pair"], 0) + value
            for pair, value in persisted.items():
                reservations[pair] = max(reservations.get(pair, 0), value)
            open_summary.extend(reservations.items())
            available = balance - sum(reservations.values())
            equity = self.state.equity_idr or balance
            allowed, reason = self.limits.check_entry(
                self.params.pair, int(time.time()), open_summary, equity
            )
            if not allowed:
                self.logger.log(
                    "RISK_BLOCK", {"alasan": reason}, level="INFO", pair=self.params.pair
                )
                return
            try:
                sizing = compute_position_size(
                    equity=equity if equity > 0 else balance,
                    risk_pct=self.params.risk_pct,
                    entry_price=signal.entry_price,
                    stop_price=signal.stop_price,
                    balance_quote=available,
                    qty_increment=self.info.quantity_increment,
                    min_qty=self.info.trade_min_traded_currency,
                    min_quote=self.info.trade_min_base_currency,
                    fee_buy_pct=self.info.trade_fee_percent_taker,
                )
            except SizingRejected as exc:
                self.logger.log(
                    "RISK_BLOCK",
                    {"alasan": exc.reason},
                    level="INFO",
                    pair=self.params.pair,
                )
                return
            allowed, reason = self.limits.check_entry(
                self.params.pair, int(time.time()), open_summary, equity,
                candidate_quote=sizing.quote_cost,
            )
            if not allowed:
                self.logger.log("RISK_BLOCK", {"alasan": reason}, pair=self.params.pair)
                return
            slots.isi(self.params.pair, sizing.quote_cost)
        try:
                if not await self._lolos_guard_entry(sizing.quantity * signal.entry_price):
                    return
                if not entry_authorized(self):
                    return
                if sizing.capped_by_balance:
                    self.logger.log(
                        "RISK_BLOCK",
                        {
                            "alasan": "risiko_efektif_diturunkan_ke_saldo",
                            "risk_target": sizing.risk_amount_target,
                            "risk_efektif": sizing.risk_amount_effective,
                        },
                        level="WARNING",
                        pair=self.params.pair,
                    )
                if not entry_authorized(self):
                    return
                self._trade_seq += 1
                position_id = (
                    f"{self.mode[0]}-{self.params.pair}-{uuid.uuid4().hex}"
                )
                client_order_id = f"smc-{position_id[-28:]}"
                order_pk = self.repo.insert_order(
                    position_id,
                    self.params.pair,
                    client_order_id,
                    "buy",
                    self.exec_settings.order_type,
                    signal.entry_price,
                    sizing.quantity,
                    sizing.quote_cost,
                    "sent",
                )
                self.pending_client_order_id = client_order_id
                self.repo.set_order_context(order_pk, {
                    "stop": signal.stop_price, "bar_time": signal.bar_time,
                    "ref_price": signal.entry_price,
                })
                self.logger.log(
                    "ORDER_SENT",
                    {
                        "side": "buy",
                        "qty": sizing.quantity,
                        "harga_acuan": signal.entry_price,
                        "client_order_id": client_order_id,
                    },
                    pair=self.params.pair,
                    position_id=position_id,
                )
                if not entry_authorized(self):
                    self.repo.update_order(order_pk, "cancelled", None)
                    self.pending_client_order_id = None
                    return
                try:
                    outcome = await self.execution.buy(
                        self.info, sizing.quantity, signal.entry_price, client_order_id
                    )
                except Exception as exc:
                    self.repo.update_order(order_pk, "unknown", None)
                    self.logger.log(
                        "ORDER_REJECTED",
                        {"alasan": str(exc), "aksi": "entry_gagal", "status": "exception"},
                        level="ERROR",
                        pair=self.params.pair,
                        position_id=position_id,
                    )
                    return
                if outcome.status not in (STATUS_FILLED, STATUS_PARTIAL) or outcome.filled_qty <= 0:
                    self.repo.update_order(order_pk, outcome.status, outcome.exchange_order_id)
                    if outcome.status in ("cancelled", "rejected"):
                        self.pending_client_order_id = None
                    self.logger.log(
                        "ORDER_REJECTED",
                        {"alasan": outcome.reason, "status": outcome.status},
                        level="WARNING",
                        pair=self.params.pair,
                        position_id=position_id,
                    )
                    return
                self.repo.settle_entry(
                    order_pk, position_id, self.params.pair, outcome, signal.stop_price
                )
                self.pending_client_order_id = None
                self.entry_cost_quote = outcome.quote_amount + outcome.fee_quote
                position = Position(
                    position_id=position_id,
                    pair=self.params.pair,
                    entry_price=outcome.avg_price,
                    quantity=outcome.filled_qty,
                    stop_price=signal.stop_price,
                    initial_stop=signal.stop_price,
                    opened_at=signal.bar_time,
                    fee_buy_pct=self.info.trade_fee_percent_taker,
                    fee_sell_pct=self.info.trade_fee_percent_taker,
                    profile=signal.profile,
                )
                self.tracker = PositionTracker(position, self.params.trailing, self.params.exit)
                self.logger.log(
                    "ORDER_FILLED",
                    {
                        "side": "buy",
                        "qty": outcome.filled_qty,
                        "harga": outcome.avg_price,
                        "fee": outcome.fee_quote,
                        "status": outcome.status,
                    },
                    pair=self.params.pair,
                    position_id=position_id,
                )
                self.logger.log(
                    "SL_SET",
                    {"stop": signal.stop_price, "r": position.r_distance},
                    pair=self.params.pair,
                    position_id=position_id,
                )
                snapshot = self.pair_state()
                snapshot.position_id = position_id
                snapshot.position_entry = outcome.avg_price
                snapshot.position_sl = signal.stop_price
                snapshot.position_qty = outcome.filled_qty
                snapshot.position_r = 0.0
                snapshot.trailing_active = False
        finally:
            if not getattr(self, "pending_client_order_id", None):
                slots.lepas(self.params.pair)

    async def _handle_action(self, action, reference_price: float) -> None:
        if self.tracker is None:
            return
        position = self.tracker.position
        if action.kind == "trail_activated":
            self.logger.log(
                "TRAIL_ACTIVATED",
                {"harga": action.price},
                pair=self.params.pair,
                position_id=position.position_id,
            )
            self.pair_state().trailing_active = True
        elif action.kind == "sl_moved":
            self.repo.update_position_stop(
                position.position_id, action.price, position.trailing_active
            )
            self.logger.log(
                "SL_MOVED",
                {"stop": action.price, "alasan": action.reason},
                pair=self.params.pair,
                position_id=position.position_id,
            )
            self.pair_state().position_sl = action.price
        elif action.kind == "exit":
            await self._exit_position(action.price, action.reason, action.reason)

    async def _exit_position(self, reference_price: float, reason: str, label: str) -> None:
        if self.tracker is None:
            return
        self.tracker.closed = False
        if getattr(self, "pending_client_order_id", None):
            self.repo.request_exit(self.tracker.position.position_id, reference_price, reason)
            self.tracker.closed = False
            await self._background_step(
                "cancel_pending_buys", lambda: self.execution.cancel_pending_buys(self.info)
            )
            return
        position = self.tracker.position
        self.tracker.closed = False
        self._trade_seq += 1
        client_order_id = f"smx-{uuid.uuid4().hex[:30]}"
        order_pk = self.repo.insert_order(
            position.position_id,
            self.params.pair,
            client_order_id,
            "sell",
            "market",
            reference_price,
            position.quantity,
            None,
            "sent",
        )
        self.pending_client_order_id = client_order_id
        self.logger.log(
            "ORDER_SENT",
            {"side": "sell", "qty": position.quantity, "alasan": label},
            pair=self.params.pair,
            position_id=position.position_id,
        )
        try:
            outcome = await self.execution.sell(
                self.info, position.quantity, reference_price, client_order_id
            )
        except Exception as exc:
            self.repo.update_order(order_pk, "unknown", None)
            self.logger.log(
                "ORDER_REJECTED",
                {"alasan": str(exc), "aksi": "exit_gagal", "status": "exception"},
                level="ERROR",
                pair=self.params.pair,
                position_id=position.position_id,
            )
            self.tracker.closed = False
            return
        if outcome.status not in (STATUS_FILLED, STATUS_PARTIAL) or outcome.filled_qty <= 0:
            if outcome.status in ("cancelled", "rejected"):
                self.pending_client_order_id = None
            self.repo.update_order(order_pk, outcome.status, outcome.exchange_order_id)
            self.logger.log(
                "ORDER_REJECTED",
                {"alasan": outcome.reason, "aksi": "exit_gagal"},
                level="ERROR",
                pair=self.params.pair,
                position_id=position.position_id,
            )
            self.tracker.closed = False
            return
        if outcome.filled_qty > position.quantity + 1e-12:
            self.repo.update_order(order_pk, "unknown", outcome.exchange_order_id)
            self.tracker.closed = False
            return
        sold = min(outcome.filled_qty, position.quantity)
        fraction = sold / position.quantity
        allocated_cost = self.entry_cost_quote * fraction
        remaining = max(0.0, position.quantity - sold)
        remaining_cost = self.entry_cost_quote - allocated_cost
        proceeds = outcome.quote_amount - outcome.fee_quote
        pnl = proceeds - allocated_cost
        self.repo.settle_exit(order_pk, position.position_id, self.params.pair, outcome,
                              remaining, remaining_cost, pnl, reason)
        self.pending_client_order_id = None
        position.quantity = remaining
        self.entry_cost_quote = remaining_cost
        self.state.pnl_total += pnl
        self.state.pnl_today += pnl
        snapshot = self.pair_state()
        if remaining > 0:
            self.tracker.closed = False
            snapshot.position_qty = remaining
        else:
            snapshot.position_id = None
            snapshot.position_entry = None
            snapshot.position_sl = None
            snapshot.position_qty = None
            snapshot.position_r = None
            snapshot.trailing_active = False
            self.tracker = None
            self.entry_cost_quote = 0.0
        try:
            self.limits.on_trade_closed(int(time.time()), pnl)
        except Exception:
            self.kill_switch.pause_entries()
            raise
        self.logger.log(
            "EXIT", {"alasan": reason, "harga": outcome.avg_price,
                     "qty": outcome.filled_qty, "pnl": pnl},
            pair=self.params.pair, position_id=position.position_id,
        )

    def _refresh_recovered_inventory(self):
        rows = [row for row in self.repo.fetch_open_positions() if row["pair"] == self.params.pair]
        if len(rows) > 1:
            raise ValueError("multiple positions require manual recovery")
        if not rows:
            self.tracker = None
            self.entry_cost_quote = 0.0
            snapshot = self.pair_state()
            snapshot.position_id = snapshot.position_entry = snapshot.position_qty = None
            snapshot.position_sl = snapshot.position_r = None
            return
        old = self.tracker
        self._restore_position(rows[0])
        if old is not None and old.position.position_id == self.tracker.position.position_id:
            self.tracker.position.bars_held = old.position.bars_held
            self.tracker.position.highest_close = old.position.highest_close
