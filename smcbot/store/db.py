import sqlite3
from pathlib import Path

SCHEMA_VERSION = 1

VALID_MODES = ("paper", "live")


class ModeMismatchError(Exception):
    pass


def resolve_data_paths(mode: str, data_root: Path) -> dict[str, Path]:
    if mode not in VALID_MODES:
        raise ValueError(f"mode tidak dikenal: {mode}")
    base = data_root / mode
    return {
        "base": base,
        "db": base / "bot.db",
        "events": base / "events.jsonl",
        "exports": base / "exports",
    }


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER NOT NULL,
    applied_at_utc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS positions (
    position_id TEXT PRIMARY KEY,
    pair TEXT NOT NULL,
    status TEXT NOT NULL,
    entry_price REAL,
    quantity REAL,
    quote_spent REAL,
    initial_sl REAL,
    current_sl REAL,
    r_value REAL,
    trailing_active INTEGER NOT NULL DEFAULT 0,
    opened_at_utc TEXT,
    closed_at_utc TEXT,
    close_reason TEXT,
    realized_pnl REAL,
    created_at_utc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS orders (
    order_pk INTEGER PRIMARY KEY AUTOINCREMENT,
    position_id TEXT,
    pair TEXT NOT NULL,
    client_order_id TEXT UNIQUE,
    exchange_order_id TEXT,
    side TEXT NOT NULL,
    order_type TEXT NOT NULL,
    price REAL,
    quantity REAL,
    quote_amount REAL,
    status TEXT NOT NULL,
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT
);
CREATE TABLE IF NOT EXISTS fills (
    fill_pk INTEGER PRIMARY KEY AUTOINCREMENT,
    order_pk INTEGER REFERENCES orders(order_pk),
    position_id TEXT,
    pair TEXT NOT NULL,
    price REAL NOT NULL,
    quantity REAL NOT NULL,
    fee_quote REAL NOT NULL,
    is_maker INTEGER NOT NULL DEFAULT 0,
    filled_at_utc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS signals (
    signal_pk INTEGER PRIMARY KEY AUTOINCREMENT,
    pair TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    bar_time INTEGER NOT NULL,
    signal_type TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at_utc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    event_pk INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type TEXT NOT NULL,
    level TEXT NOT NULL,
    pair TEXT,
    position_id TEXT,
    payload TEXT NOT NULL,
    created_at_utc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS equity_snapshots (
    snapshot_pk INTEGER PRIMARY KEY AUTOINCREMENT,
    equity_idr REAL NOT NULL,
    balance_idr REAL NOT NULL,
    unrealized_pnl REAL NOT NULL,
    created_at_utc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS config_snapshots (
    snapshot_pk INTEGER PRIMARY KEY AUTOINCREMENT,
    config_json TEXT NOT NULL,
    created_at_utc TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_type ON events(event_type);
CREATE INDEX IF NOT EXISTS idx_events_pair ON events(pair);
CREATE INDEX IF NOT EXISTS idx_orders_position ON orders(position_id);
CREATE INDEX IF NOT EXISTS idx_fills_position ON fills(position_id);
CREATE INDEX IF NOT EXISTS idx_signals_pair ON signals(pair, bar_time);
"""


def open_db(mode: str, data_root: Path) -> sqlite3.Connection:
    paths = resolve_data_paths(mode, data_root)
    paths["base"].mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(paths["db"], isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.executescript(SCHEMA_SQL)
    _init_meta(conn, mode)
    return conn


def _init_meta(conn: sqlite3.Connection, mode: str) -> None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", ("mode",)).fetchone()
    if row is None:
        conn.execute("INSERT INTO meta (key, value) VALUES (?, ?)", ("mode", mode))
    elif row["value"] != mode:
        conn.close()
        raise ModeMismatchError(
            f"database ini milik mode {row['value']}, aplikasi berjalan mode {mode}"
        )
    version_row = conn.execute(
        "SELECT MAX(version) AS v FROM schema_version"
    ).fetchone()
    if version_row["v"] is None:
        conn.execute(
            "INSERT INTO schema_version (version, applied_at_utc) "
            "VALUES (?, strftime('%Y-%m-%dT%H:%M:%fZ','now'))",
            (SCHEMA_VERSION,),
        )
    elif version_row["v"] != SCHEMA_VERSION:
        conn.close()
        raise ModeMismatchError(
            f"versi skema database {version_row['v']} tidak cocok dengan "
            f"versi aplikasi {SCHEMA_VERSION}"
        )
