import contextlib
import json
import re
from pathlib import Path
from typing import Any

from smcbot.store.repository import Repository, utc_now_iso

EVENT_TYPES = (
    "STARTUP",
    "SHUTDOWN",
    "CONFIG",
    "SIGNAL",
    "RISK_BLOCK",
    "ORDER_SENT",
    "ORDER_FILLED",
    "ORDER_REJECTED",
    "SL_SET",
    "TRAIL_ACTIVATED",
    "SL_MOVED",
    "EXIT",
    "RECONCILE",
    "SCAN",
    "API_ERROR",
    "CIRCUIT_OPEN",
    "KILL_SWITCH",
    "DEADMAN",
)

LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")

SENSITIVE_KEY_RE = re.compile(
    r"(secret|api[_-]?key|apikey|token|password|sign|credential)", re.IGNORECASE
)

REDACTED = "***REDACTED***"


def redact(value: Any) -> Any:
    if isinstance(value, dict):
        out = {}
        for key, val in value.items():
            if isinstance(key, str) and SENSITIVE_KEY_RE.search(key):
                out[key] = REDACTED
            else:
                out[key] = redact(val)
        return out
    if isinstance(value, (list, tuple)):
        return [redact(item) for item in value]
    return value


class EventLogger:
    def __init__(
        self,
        jsonl_path: Path,
        repository: Repository | None = None,
        max_bytes: int = 10_000_000,
        max_backups: int = 5,
    ):
        self._path = jsonl_path
        self._repo = repository
        self._max_bytes = max_bytes
        self._max_backups = max_backups
        self._listener = None
        self._path.parent.mkdir(parents=True, exist_ok=True)

    def set_listener(self, listener) -> None:
        self._listener = listener

    def log(
        self,
        event_type: str,
        payload: dict[str, Any] | None = None,
        level: str = "INFO",
        pair: str | None = None,
        position_id: str | None = None,
    ) -> dict[str, Any]:
        if event_type not in EVENT_TYPES:
            raise ValueError(f"event_type tidak dikenal: {event_type}")
        if level not in LEVELS:
            raise ValueError(f"level tidak dikenal: {level}")
        clean_payload = redact(payload or {})
        record = {
            "ts_utc": utc_now_iso(),
            "event_type": event_type,
            "level": level,
            "pair": pair,
            "position_id": position_id,
            "payload": clean_payload,
        }
        self._rotate_if_needed()
        with self._path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        if self._repo is not None:
            self._repo.insert_event(
                event_type,
                level,
                clean_payload,
                pair=pair,
                position_id=position_id,
                created_at_utc=record["ts_utc"],
            )
        if self._listener is not None:
            with contextlib.suppress(Exception):
                self._listener(record)
        return record

    def _rotate_if_needed(self) -> None:
        if not self._path.exists() or self._path.stat().st_size < self._max_bytes:
            return
        for index in range(self._max_backups - 1, 0, -1):
            src = self._path.with_suffix(self._path.suffix + f".{index}")
            dst = self._path.with_suffix(self._path.suffix + f".{index + 1}")
            if src.exists():
                src.replace(dst)
        self._path.replace(self._path.with_suffix(self._path.suffix + ".1"))


class SafetyLogger:
    """Logging is not a prerequisite for settling exchange inventory.

    Failure pauses entries, leaves exits operational and records a sticky in-memory alarm.
    """
    def __init__(self, logger, kill_switch):
        self._logger = logger
        self._kill = kill_switch
        self.failed = False

    def __getattr__(self, name):
        return getattr(self._logger, name)

    def log(self, *args, **kwargs):
        try:
            return self._logger.log(*args, **kwargs)
        except Exception:
            self.failed = True
            try:
                self._kill.pause_entries()
            except Exception:
                self.persistence_failed = True
            return None
