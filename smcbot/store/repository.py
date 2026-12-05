import json
import math
import sqlite3
from datetime import UTC, datetime
from typing import Any


def utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


class Repository:
    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn

    @property
    def conn(self) -> sqlite3.Connection:
        return self._conn

    def insert_event(
        self,
        event_type: str,
        level: str,
        payload: dict[str, Any],
        pair: str | None = None,
        position_id: str | None = None,
        created_at_utc: str | None = None,
    ) -> int:
        cur = self._conn.execute(
            "INSERT INTO events (event_type, level, pair, position_id, payload, created_at_utc) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                event_type,
                level,
                pair,
                position_id,
                json.dumps(payload, ensure_ascii=False),
                created_at_utc or utc_now_iso(),
            ),
        )
        return int(cur.lastrowid)

    def insert_signal(
        self,
        pair: str,
        timeframe: str,
        bar_time: int,
        signal_type: str,
        payload: dict[str, Any],
    ) -> int:
        cur = self._conn.execute(
            "INSERT INTO signals (pair, timeframe, bar_time, signal_type, payload, created_at_utc) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                pair,
                timeframe,
                bar_time,
                signal_type,
                json.dumps(payload, ensure_ascii=False),
                utc_now_iso(),
            ),
        )
        return int(cur.lastrowid)

    def insert_config_snapshot(self, config_json: str) -> int:
        cur = self._conn.execute(
            "INSERT INTO config_snapshots (config_json, created_at_utc) VALUES (?, ?)",
            (config_json, utc_now_iso()),
        )
        return int(cur.lastrowid)

    def insert_equity_snapshot(
        self, equity_idr: float, balance_idr: float, unrealized_pnl: float
    ) -> int:
        cur = self._conn.execute(
            "INSERT INTO equity_snapshots "
            "(equity_idr, balance_idr, unrealized_pnl, created_at_utc) VALUES (?, ?, ?, ?)",
            (equity_idr, balance_idr, unrealized_pnl, utc_now_iso()),
        )
        return int(cur.lastrowid)

    def fetch_events(
        self,
        limit: int = 200,
        level: str | None = None,
        pair: str | None = None,
    ) -> list[sqlite3.Row]:
        query = "SELECT * FROM events"
        clauses = []
        args: list[Any] = []
        if level is not None:
            clauses.append("level = ?")
            args.append(level)
        if pair is not None:
            clauses.append("pair = ?")
            args.append(pair)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY event_pk DESC LIMIT ?"
        args.append(limit)
        return self._conn.execute(query, args).fetchall()

    def fetch_meta(self, key: str) -> str | None:
        row = self._conn.execute(
            "SELECT value FROM meta WHERE key = ?", (key,)
        ).fetchone()
        return row["value"] if row else None

    def set_meta(self, key: str, value: str) -> None:
        self._conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    def insert_position(
        self,
        position_id: str,
        pair: str,
        entry_price: float,
        quantity: float,
        quote_spent: float,
        initial_sl: float,
        r_value: float,
        opened_at_utc: str | None = None,
    ) -> None:
        self._conn.execute(
            "INSERT INTO positions (position_id, pair, status, entry_price, quantity, "
            "quote_spent, initial_sl, current_sl, r_value, trailing_active, opened_at_utc, "
            "created_at_utc) VALUES (?, ?, 'open', ?, ?, ?, ?, ?, ?, 0, ?, ?)",
            (
                position_id,
                pair,
                entry_price,
                quantity,
                quote_spent,
                initial_sl,
                initial_sl,
                r_value,
                opened_at_utc or utc_now_iso(),
                utc_now_iso(),
            ),
        )

    def update_position_stop(
        self, position_id: str, current_sl: float, trailing_active: bool
    ) -> None:
        self._conn.execute(
            "UPDATE positions SET current_sl = ?, trailing_active = ? WHERE position_id = ?",
            (current_sl, 1 if trailing_active else 0, position_id),
        )

    def close_position(
        self, position_id: str, close_reason: str, realized_pnl: float | None
    ) -> None:
        self._conn.execute(
            "UPDATE positions SET status = 'closed', closed_at_utc = ?, close_reason = ?, "
            "realized_pnl = ? WHERE position_id = ?",
            (utc_now_iso(), close_reason, realized_pnl, position_id),
        )

    def fetch_open_positions(self) -> list[sqlite3.Row]:
        return self._conn.execute(
            "SELECT * FROM positions WHERE status = 'open' ORDER BY created_at_utc"
        ).fetchall()

    def fetch_closed_trades(self, limit: int = 1000) -> list[sqlite3.Row]:
        return self._conn.execute(
            "SELECT * FROM positions WHERE status != 'open' "
            "ORDER BY closed_at_utc DESC LIMIT ?",
            (limit,),
        ).fetchall()

    def insert_order(
        self,
        position_id: str | None,
        pair: str,
        client_order_id: str | None,
        side: str,
        order_type: str,
        price: float | None,
        quantity: float | None,
        quote_amount: float | None,
        status: str,
    ) -> int:
        cur = self._conn.execute(
            "INSERT INTO orders (position_id, pair, client_order_id, exchange_order_id, "
            "side, order_type, price, quantity, quote_amount, status, created_at_utc) "
            "VALUES (?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?)",
            (
                position_id,
                pair,
                client_order_id,
                side,
                order_type,
                price,
                quantity,
                quote_amount,
                status,
                utc_now_iso(),
            ),
        )
        return int(cur.lastrowid)

    def update_order(
        self, order_pk: int, status: str, exchange_order_id: str | None = None
    ) -> None:
        self._conn.execute(
            "UPDATE orders SET status = ?, exchange_order_id = COALESCE(?, exchange_order_id), "
            "updated_at_utc = ? WHERE order_pk = ?",
            (status, exchange_order_id, utc_now_iso(), order_pk),
        )

    def insert_fill(
        self,
        order_pk: int | None,
        position_id: str | None,
        pair: str,
        price: float,
        quantity: float,
        fee_quote: float,
        is_maker: bool = False,
    ) -> int:
        cur = self._conn.execute(
            "INSERT INTO fills (order_pk, position_id, pair, price, quantity, fee_quote, "
            "is_maker, filled_at_utc) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                order_pk,
                position_id,
                pair,
                price,
                quantity,
                fee_quote,
                1 if is_maker else 0,
                utc_now_iso(),
            ),
        )
        return int(cur.lastrowid)

    def fetch_pending_orders(self) -> list[sqlite3.Row]:
        return self._conn.execute(
            "SELECT * FROM orders WHERE lower(status) NOT IN "
            "('filled', 'partial', 'cancelled', 'rejected') OR "
            "(side = 'buy' AND lower(status) IN ('filled', 'partial') "
            "AND NOT EXISTS (SELECT 1 FROM positions "
            "WHERE positions.position_id = orders.position_id)) "
            "ORDER BY order_pk"
        ).fetchall()

    def begin_attempt(self, root_id: str, client_id: str, pair: str, side: str) -> None:
        self._conn.execute(
            "INSERT INTO execution_attempts "
            "(client_order_id, root_client_order_id, pair, side, state, "
            "created_at_utc, updated_at_utc) "
            "VALUES (?, ?, ?, ?, 'submitting', ?, ?)",
            (client_id, root_id, pair, side, utc_now_iso(), utc_now_iso()),
        )

    def snapshot_attempt(self, client_id: str, state: str, snapshot: dict) -> None:
        self._conn.execute(
            "UPDATE execution_attempts SET state = ?, snapshot_json = ?, updated_at_utc = ? "
            "WHERE client_order_id = ?",
            (state, json.dumps(snapshot, allow_nan=False), utc_now_iso(), client_id),
        )

    def settle_entry(self, order_pk, position_id, pair, outcome, stop) -> None:
        self._validate_outcome(outcome)
        if not math.isfinite(stop) or stop <= 0:
            raise ValueError("stop tidak valid")
        self._conn.execute("SAVEPOINT settle_entry")
        try:
            row = self._conn.execute(
                "SELECT status FROM orders WHERE order_pk = ?", (order_pk,)
            ).fetchone()
            if row is None or row["status"] not in ("sent", "unknown", "submitting"):
                raise ValueError("entry sudah diterapkan atau intent hilang")
            self.insert_fill(order_pk, position_id, pair, outcome.avg_price,
                             outcome.filled_qty, outcome.fee_quote)
            self.insert_position(position_id, pair, outcome.avg_price, outcome.filled_qty,
                                 outcome.quote_amount + outcome.fee_quote, stop,
                                 outcome.avg_price - stop)
            self.update_order(order_pk, outcome.status, outcome.exchange_order_id)
            self._conn.execute("RELEASE settle_entry")
        except BaseException:
            self._conn.execute("ROLLBACK TO settle_entry")
            self._conn.execute("RELEASE settle_entry")
            raise

    def settle_exit(self, order_pk, position_id, pair, outcome, remaining, cost, pnl, reason):
        self._validate_outcome(outcome)
        if not all(math.isfinite(v) for v in (remaining, cost, pnl)) or remaining < 0 or cost < 0:
            raise ValueError("residual tidak valid")
        self._conn.execute("SAVEPOINT settle_exit")
        try:
            row = self._conn.execute(
                "SELECT status FROM orders WHERE order_pk = ?", (order_pk,)
            ).fetchone()
            if row is None or row["status"] not in ("sent", "unknown", "submitting"):
                raise ValueError("exit sudah diterapkan atau intent hilang")
            position = self._conn.execute(
                "SELECT quantity, quote_spent FROM positions WHERE position_id = ? "
                "AND pair = ? AND status = 'open'",
                (position_id, pair),
            ).fetchone()
            if position is None or not math.isclose(
                float(position["quantity"]), remaining + outcome.filled_qty,
                rel_tol=1e-9, abs_tol=1e-12,
            ):
                raise ValueError("qty residual tidak cocok inventori")
            self.insert_fill(order_pk, position_id, pair, outcome.avg_price,
                             outcome.filled_qty, outcome.fee_quote)
            self._conn.execute(
                "INSERT OR IGNORE INTO position_basis VALUES (?, ?, ?)",
                (position_id, position["quantity"], position["quote_spent"]),
            )
            self._conn.execute(
                "UPDATE positions SET quantity = ?, quote_spent = ?, "
                "realized_pnl = COALESCE(realized_pnl, 0) + ? WHERE position_id = ?",
                (remaining, cost, pnl, position_id),
            )
            self._record_realized(order_pk, position_id, outcome.filled_qty,
                                  float(position["quote_spent"]) / float(position["quantity"]), pnl)
            if remaining == 0:
                self._conn.execute("DELETE FROM exit_requests WHERE position_id=?", (position_id,))
                self._conn.execute(
                    "UPDATE positions SET status = 'closed', close_reason = ?, closed_at_utc = ?, "
                    "quantity = (SELECT entry_quantity FROM position_basis WHERE position_id = ?), "
                    "quote_spent = (SELECT entry_cost FROM position_basis WHERE position_id = ?) "
                    "WHERE position_id = ?",
                    (reason, self._position_close_time(position_id),
                     position_id, position_id, position_id),
                )
            self.update_order(order_pk, outcome.status, outcome.exchange_order_id)
            self._conn.execute("RELEASE settle_exit")
        except BaseException:
            self._conn.execute("ROLLBACK TO settle_exit")
            self._conn.execute("RELEASE settle_exit")
            raise

    def record_execution_trade(self, pair, client_id, trade):
        payload = json.dumps(trade, sort_keys=True, allow_nan=False)
        row = self._conn.execute(
            "SELECT client_order_id, trade_json FROM execution_trades WHERE pair=? AND trade_id=?",
            (pair, str(trade["tradeId"])),
        ).fetchone()
        if row is not None:
            if row["client_order_id"] != client_id or row["trade_json"] != payload:
                raise ValueError("trade_id_conflict")
            return
        self._conn.execute(
            "INSERT INTO execution_trades VALUES (?, ?, ?, ?)",
            (pair, str(trade["tradeId"]), client_id, payload),
        )

    def set_order_context(self, order_pk, context):
        self._conn.execute(
            "INSERT INTO order_context (order_pk, context_json) VALUES (?, ?)",
            (order_pk, json.dumps(context, allow_nan=False)),
        )

    def fetch_attempts(self, root_id):
        return self._conn.execute(
            "SELECT * FROM execution_attempts WHERE root_client_order_id = ? "
            "ORDER BY created_at_utc",
            (root_id,),
        ).fetchall()

    def fetch_order_context(self, order_pk):
        row = self._conn.execute(
            "SELECT context_json FROM order_context WHERE order_pk = ?", (order_pk,)
        ).fetchone()
        return json.loads(row["context_json"]) if row else None

    @staticmethod
    def _validate_outcome(outcome):
        values = (outcome.filled_qty, outcome.avg_price, outcome.fee_quote)
        if outcome.status not in ("filled", "partial") or not all(
            v is not None and math.isfinite(v) for v in values
        ):
            raise ValueError("outcome belum terverifikasi")
        if outcome.filled_qty <= 0 or outcome.avg_price <= 0 or outcome.fee_quote < 0:
            raise ValueError("outcome tidak valid")

    def request_exit(self, position_id, price, reason):
        if not math.isfinite(price) or price <= 0:
            raise ValueError("exit price tidak valid")
        self._conn.execute(
            "INSERT INTO exit_requests VALUES (?, ?, ?) ON CONFLICT(position_id) "
            "DO UPDATE SET reason=excluded.reason, ref_price=excluded.ref_price",
            (position_id, reason, price),
        )

    def fetch_exit_request(self, position_id):
        return self._conn.execute(
            "SELECT * FROM exit_requests WHERE position_id=?", (position_id,),
        ).fetchone()

    def _record_realized(self, order_pk, position_id, quantity, unit_cost, pnl):
        trades = self._conn.execute(
            "SELECT t.* FROM execution_trades t JOIN execution_attempts a "
            "ON a.client_order_id=t.client_order_id JOIN orders o "
            "ON o.client_order_id=a.root_client_order_id "
            "WHERE o.order_pk=? AND NOT EXISTS "
            "(SELECT 1 FROM realized_events e WHERE e.event_id=t.pair || ':' || t.trade_id)",
            (order_pk,),
        ).fetchall()
        if not trades:
            previous = self._conn.execute(
                "SELECT COALESCE(SUM(quantity),0) FROM fills WHERE order_pk=?", (order_pk,),
            ).fetchone()[0]
            self._conn.execute(
                "INSERT INTO realized_events VALUES (?, ?, ?, ?)",
                (f"order:{order_pk}:{previous + quantity:.12g}", position_id, pnl, utc_now_iso()),
            )
            return
        decoded = [(row, json.loads(row["trade_json"])) for row in trades]
        if not math.isclose(sum(float(t["qty"]) for _, t in decoded), quantity,
                            rel_tol=1e-9, abs_tol=1e-12):
            raise ValueError("realized trade quantity mismatch")
        for row, trade in decoded:
            timestamp = utc_now_iso()
            if "time" in trade:
                timestamp = datetime.fromtimestamp(float(trade["time"]) / 1000, tz=UTC).isoformat()
            amount = float(trade["quoteQty"]) - float(trade["commission"])
            amount -= float(trade["qty"]) * unit_cost
            self._conn.execute(
                "INSERT INTO realized_events VALUES (?, ?, ?, ?)",
                (f"{row['pair']}:{row['trade_id']}", position_id, amount, timestamp),
            )

    def fetch_realized_events(self):
        return self._conn.execute(
            "SELECT realized_pnl, closed_at_utc FROM realized_events UNION ALL "
            "SELECT realized_pnl, closed_at_utc FROM positions p WHERE p.status='closed' "
            "AND p.realized_pnl IS NOT NULL AND NOT EXISTS "
            "(SELECT 1 FROM realized_events e WHERE e.position_id=p.position_id)"
        ).fetchall()

    def apply_recovered(self, intent, outcome, terminal, stop=None):
        qty, quote, fee = outcome.filled_qty, outcome.quote_amount, outcome.fee_quote
        if not all(math.isfinite(v) and v >= 0 for v in (qty, quote, fee)):
            raise ValueError("recovery cumulative invalid")
        if qty > 0:
            self._validate_outcome(outcome)
        self._conn.execute("SAVEPOINT recovery_apply")
        try:
            progress = self._conn.execute(
                "SELECT * FROM recovery_progress WHERE order_pk=?", (intent["order_pk"],),
            ).fetchone()
            old = (progress["applied_qty"], progress["applied_quote"], progress["applied_fee"]) \
                if progress else (0, 0, 0)
            delta = [new - prev for new, prev in zip((qty, quote, fee), old, strict=True)]
            if any(v < -1e-9 for v in delta):
                raise ValueError("recovery cumulative regressed")
            dq, dc, df = (max(0, v) for v in delta)
            if dq == 0 and (dc != 0 or df != 0):
                raise ValueError("fee/cost correction needs review")
            position = self._conn.execute(
                "SELECT * FROM positions WHERE position_id=?", (intent["position_id"],),
            ).fetchone()
            if dq > 0:
                if intent["side"] == "buy":
                    if stop is None or not math.isfinite(stop) or stop <= 0:
                        raise ValueError("recovery stop missing")
                    if position is None:
                        self.insert_position(intent["position_id"], intent["pair"], dc / dq,
                                             dq, dc + df, stop, dc / dq - stop)
                    elif position["status"] == "open":
                        new_qty = float(position["quantity"]) + dq
                        avg = (float(position["entry_price"]) * float(position["quantity"]) + dc)
                        avg /= new_qty
                        self._conn.execute(
                            "UPDATE positions SET quantity=?, quote_spent=quote_spent+?, "
                            "entry_price=?, r_value=?-initial_sl WHERE position_id=?",
                            (new_qty, dc + df, avg, avg, intent["position_id"]),
                        )
                    else:
                        raise ValueError("late buy after close requires review")
                    self._conn.execute(
                        "INSERT INTO position_basis VALUES (?, ?, ?) ON CONFLICT(position_id) "
                        "DO UPDATE SET entry_quantity=entry_quantity+excluded.entry_quantity, "
                        "entry_cost=entry_cost+excluded.entry_cost",
                        (intent["position_id"], dq, dc + df),
                    )
                else:
                    if position is None or position["status"] != "open":
                        raise ValueError("sell recovery position missing")
                    original = float(position["quantity"])
                    if dq > original + 1e-12 or original <= 0:
                        raise ValueError("sell recovery exceeds residual")
                    unit_cost = float(position["quote_spent"]) / original
                    allocated = unit_cost * dq
                    pnl = dc - df - allocated
                    remaining = max(0, original - dq)
                    self._conn.execute(
                        "INSERT OR IGNORE INTO position_basis VALUES (?, ?, ?)",
                        (intent["position_id"], original, position["quote_spent"]),
                    )
                    self._conn.execute(
                        "UPDATE positions SET quantity=?, quote_spent=?, "
                        "realized_pnl=COALESCE(realized_pnl,0)+? WHERE position_id=?",
                        (remaining, max(0, float(position["quote_spent"]) - allocated),
                         pnl, intent["position_id"]),
                    )
                    self._record_realized(intent["order_pk"], intent["position_id"], dq,
                                          unit_cost, pnl)
                    if remaining == 0:
                        self._close_recovered_position(intent["position_id"])
                self.insert_fill(intent["order_pk"], intent["position_id"], intent["pair"],
                                 dc / dq, dq, df)
            self._conn.execute(
                "INSERT INTO recovery_progress VALUES (?, ?, ?, ?) ON CONFLICT(order_pk) "
                "DO UPDATE SET applied_qty=excluded.applied_qty, "
                "applied_quote=excluded.applied_quote, applied_fee=excluded.applied_fee",
                (intent["order_pk"], qty, quote, fee),
            )
            status = "unknown"
            if terminal:
                status = "cancelled" if qty == 0 else (
                    "filled" if qty >= float(intent["quantity"]) else "partial"
                )
            self.update_order(intent["order_pk"], status)
            self._conn.execute("RELEASE recovery_apply")
        except BaseException:
            self._conn.execute("ROLLBACK TO recovery_apply")
            self._conn.execute("RELEASE recovery_apply")
            raise

    def _close_recovered_position(self, position_id):
        self._conn.execute(
            "UPDATE positions SET status='closed', close_reason='recovered_exit', closed_at_utc=?, "
            "quantity=(SELECT entry_quantity FROM position_basis WHERE position_id=?), "
            "quote_spent=(SELECT entry_cost FROM position_basis WHERE position_id=?) "
            "WHERE position_id=?", (self._position_close_time(position_id),
                                    position_id, position_id, position_id),
        )
        self._conn.execute("DELETE FROM exit_requests WHERE position_id=?", (position_id,))

    def fetch_loss_outcomes(self):
        return self._conn.execute(
            "SELECT position_id, realized_pnl, closed_at_utc FROM positions "
            "WHERE status='closed' AND realized_pnl IS NOT NULL "
            "ORDER BY closed_at_utc, position_id"
        ).fetchall()

    def _position_close_time(self, position_id):
        rows = self._conn.execute(
            "SELECT closed_at_utc FROM realized_events WHERE position_id=? "
            "AND closed_at_utc != 'UNALLOCATED'", (position_id,),
        ).fetchall()
        if not rows:
            return utc_now_iso()
        times = [datetime.fromisoformat(r[0].replace("Z", "+00:00")) for r in rows]
        return max(times).isoformat()
