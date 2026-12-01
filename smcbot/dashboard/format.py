import time
from datetime import UTC, datetime, timedelta, timezone

WIB = timezone(timedelta(hours=7), "WIB")


def waktu_wib(ts_utc: str) -> str:
    try:
        dt = datetime.fromisoformat(str(ts_utc).replace("Z", "+00:00"))
    except ValueError:
        return str(ts_utc)[11:19]
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(WIB).strftime("%H:%M:%S")


def jam_wib_sekarang(now: float | None = None) -> str:
    dt = datetime.fromtimestamp(now if now is not None else time.time(), tz=WIB)
    return dt.strftime("%H:%M:%S")


def label_timeframe(tf: str | None) -> str:
    if not tf:
        return "-"
    if tf.upper() == "1D":
        return "1D"
    return f"{tf}m"


def format_idr(value: float | None) -> str:
    if value is None:
        return "-"
    if abs(value) >= 1:
        return f"Rp{value:,.0f}".replace(",", ".")
    return f"Rp{value:,.2f}".replace(",", ".")


def format_price(value: float | None) -> str:
    if value is None:
        return "-"
    if value >= 1000:
        return f"{value:,.0f}".replace(",", ".")
    return f"{value:.8g}"


def format_pct(value: float | None, digits: int = 2) -> str:
    if value is None:
        return "-"
    return f"{value:+.{digits}f}%"


def format_ratio(value: float | None, digits: int = 2) -> str:
    if value is None:
        return "-"
    return f"{value:.{digits}f}"


def format_duration(seconds: float | None) -> str:
    if seconds is None or seconds < 0:
        return "-"
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}d"
    if seconds < 3600:
        return f"{seconds // 60}m{seconds % 60:02d}d"
    if seconds < 86400:
        return f"{seconds // 3600}j{(seconds % 3600) // 60:02d}m"
    return f"{seconds // 86400}h{(seconds % 86400) // 3600:02d}j"


def format_uptime(started_at: float, now: float | None = None) -> str:
    if started_at <= 0:
        return "-"
    return format_duration((now if now is not None else time.time()) - started_at)


def bias_label(bias: int) -> str:
    if bias > 0:
        return "naik"
    if bias < 0:
        return "turun"
    return "netral"


SPARK_CHARS = " ▁▂▃▄▅▆▇█"


def sparkline_text(values: list[float], width: int = 40) -> str:
    if not values:
        return ""
    sampled = values[-width:]
    low = min(sampled)
    high = max(sampled)
    if high <= low:
        return SPARK_CHARS[4] * len(sampled)
    span = high - low
    chars = []
    for value in sampled:
        idx = 1 + int((value - low) / span * (len(SPARK_CHARS) - 2))
        idx = min(idx, len(SPARK_CHARS) - 1)
        chars.append(SPARK_CHARS[idx])
    return "".join(chars)


LABEL_EVENT = {
    "STARTUP": "mulai",
    "SHUTDOWN": "berhenti",
    "CONFIG": "config",
    "SIGNAL": "sinyal",
    "RISK_BLOCK": "entry diblokir",
    "ORDER_SENT": "order dikirim",
    "ORDER_FILLED": "order terisi",
    "ORDER_REJECTED": "order ditolak",
    "SL_SET": "SL dipasang",
    "TRAIL_ACTIVATED": "trailing aktif",
    "SL_MOVED": "SL digeser",
    "EXIT": "posisi tutup",
    "RECONCILE": "rekonsiliasi",
    "SCAN": "scan",
    "API_ERROR": "gangguan API",
    "CIRCUIT_OPEN": "sirkuit terbuka",
    "KILL_SWITCH": "kill switch",
}


def nilai_ringkas(value) -> str:
    if isinstance(value, bool):
        return "ya" if value else "tidak"
    if isinstance(value, int | float):
        if abs(value) >= 1000:
            return f"{value:,.0f}".replace(",", ".")
        return f"{value:.8g}"
    return str(value)


def payload_ringkas(payload, max_keys: int = 3, max_len: int = 90) -> str:
    if not isinstance(payload, dict):
        return ""
    parts = []
    for key, value in payload.items():
        if isinstance(value, dict | list | tuple):
            continue
        parts.append(f"{key} {nilai_ringkas(value)}")
        if len(parts) >= max_keys:
            break
    return "  ".join(parts)[:max_len]


def format_log_minimal(record: dict) -> tuple[str, str, str, str]:
    waktu = waktu_wib(record.get("ts_utc", ""))
    tipe = str(record.get("event_type", ""))
    label = LABEL_EVENT.get(tipe, tipe.lower().replace("_", " "))
    pair = str(record.get("pair") or "")
    isi = payload_ringkas(record.get("payload"))
    return waktu, pair, label, isi


def cocok_filter(record: dict, teks_baris: str, kata: str) -> bool:
    if not kata:
        return True
    kata = kata.lower()
    if kata in teks_baris.lower():
        return True
    if kata in str(record.get("event_type", "")).lower():
        return True
    return kata in str(record.get("pair") or "").lower()


def trade_rows_from_db(rows) -> list[dict]:
    trades = []
    for row in rows:
        pnl = row["realized_pnl"]
        if pnl is None:
            continue
        quantity = row["quantity"] or 0.0
        r_value = row["r_value"] or 0.0
        risk = r_value * quantity
        trades.append(
            {
                "pair": row["pair"],
                "pnl": float(pnl),
                "r_multiple": (float(pnl) / risk) if risk > 0 else None,
                "duration_sec": _duration_from_row(row),
            }
        )
    return trades


def _duration_from_row(row) -> float | None:
    opened = row["opened_at_utc"]
    closed = row["closed_at_utc"]
    if not opened or not closed:
        return None
    try:
        start = datetime.fromisoformat(str(opened).replace("Z", "+00:00"))
        end = datetime.fromisoformat(str(closed).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (end - start).total_seconds()
