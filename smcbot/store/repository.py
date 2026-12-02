import json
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
