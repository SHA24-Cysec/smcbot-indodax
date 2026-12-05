import json
import math
from datetime import UTC, datetime, timedelta, timezone

from smcbot.settings.schema import RiskSettings

WIB = timezone(timedelta(hours=7), "WIB")


def day_key_wib(now_ts: int) -> str:
    """Kunci hari berdasarkan tanggal WIB (UTC+7), reset pukul 00:00 WIB."""
    return datetime.fromtimestamp(now_ts, tz=WIB).strftime("%Y-%m-%d")


def ts_dari_iso(ts_iso: str) -> int | None:
    try:
        dt = datetime.fromisoformat(str(ts_iso).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return int(dt.timestamp())


class RiskLimits:
    def __init__(self, settings: RiskSettings, repository=None):
        self._settings = settings
        self._consecutive_losses = 0
        self._cooldown_until: int | None = None
        self._daily_pnl: dict[str, float] = {}
        self._repo = repository
        if repository is not None:
            raw = repository.fetch_meta("risk_cooldown")
            if raw is not None:
                saved = json.loads(raw)
                losses, until = saved["losses"], saved["until"]
                if type(losses) is not int or losses < 0 or (
                    until is not None and (type(until) is not int or until < 0)
                ):
                    raise ValueError("cooldown tersimpan tidak valid")
                self._consecutive_losses, self._cooldown_until = losses, until

    def restore_cooldown_from_events(self, rows):
        """Without a repository callers supply completed-position outcomes, not fills."""
        if self._repo is not None:
            rows = self._repo.fetch_loss_outcomes()
        events = []
        for row in rows:
            timestamp = ts_dari_iso(row["closed_at_utc"])
            if timestamp is None:
                raise ValueError("waktu outcome cooldown tidak diketahui")
            pnl = float(row["realized_pnl"])
            if not math.isfinite(pnl):
                raise ValueError("PnL tidak finite")
            events.append((timestamp, str(dict(row).get("position_id", "")), pnl))
        losses = 0
        until = None
        for timestamp, _, pnl in sorted(events):
            losses = losses + 1 if pnl < 0 else 0
            threshold = self._settings.cooldown_after_losses
            if threshold is not None and losses >= threshold:
                until = max(until or 0, timestamp + self._settings.cooldown_minutes * 60)
        if self._repo is not None:
            raw = self._repo.fetch_meta("risk_cooldown")
            legacy = json.loads(raw) if raw else {}
            if legacy.get("policy") != "closed_position_v1":
                until = max(until or 0, self._cooldown_until or 0) or None
                self._repo.set_meta("cooldown_legacy_floor", str(until or 0))
            floor = int(self._repo.fetch_meta("cooldown_legacy_floor") or 0)
            until = max(until or 0, floor) or None
            self._repo.set_meta("risk_cooldown", json.dumps({
                "losses": losses, "until": until, "policy": "closed_position_v1",
            }))
        self._consecutive_losses, self._cooldown_until = losses, until

    @property
    def settings(self) -> RiskSettings:
        return self._settings

    @staticmethod
    def _day_key(now_ts: int) -> str:
        return day_key_wib(now_ts)

    def daily_pnl(self, now_ts: int) -> float:
        return self._daily_pnl.get(self._day_key(now_ts), 0.0)

    def seed_from_closed_trades(self, rows, now_ts: int) -> float:
        """Muat ulang PnL terealisasi hari ini (WIB) dari trade tertutup di DB.

        Dipanggil saat startup supaya batas rugi harian tetap berlaku
        setelah bot restart. Mengembalikan PnL hari ini hasil seed.
        """
        today = self._day_key(now_ts)
        total = 0.0
        for row in rows:
            closed_at = row["closed_at_utc"]
            pnl = row["realized_pnl"]
            if closed_at is None or pnl is None:
                continue
            ts = ts_dari_iso(closed_at)
            if ts is None or self._day_key(ts) != today:
                continue
            amount = float(pnl)
            if not math.isfinite(amount):
                raise ValueError("PnL tidak finite")
            total += amount
            if not math.isfinite(total):
                raise ValueError("PnL overflow")
        self._daily_pnl[today] = total
        if self._repo is not None:
            self.restore_cooldown_from_events(())
        return total

    def on_trade_closed(self, now_ts: int, pnl: float) -> None:
        if self._repo is not None:
            self.seed_from_closed_trades(self._repo.fetch_realized_events(), now_ts)
            return
        if not math.isfinite(pnl):
            raise ValueError("PnL tidak finite")
        key = self._day_key(now_ts)
        self._daily_pnl[key] = self._daily_pnl.get(key, 0.0) + pnl
        if pnl < 0:
            self._consecutive_losses += 1
        else:
            self._consecutive_losses = 0
        threshold = self._settings.cooldown_after_losses
        if threshold is not None and self._consecutive_losses >= threshold:
            self._cooldown_until = now_ts + self._settings.cooldown_minutes * 60

        if self._repo is not None:
            self._repo.set_meta("risk_cooldown", json.dumps({
                "losses": self._consecutive_losses, "until": self._cooldown_until,
            }))

    def check_entry(
        self,
        pair: str,
        now_ts: int,
        open_positions: list[tuple[str, float]],
        equity: float,
        candidate_quote: float = 0.0,
    ) -> tuple[bool, str]:
        settings = self._settings
        if (not math.isfinite(equity) or equity <= 0
                or not math.isfinite(candidate_quote) or candidate_quote < 0
                or any(not math.isfinite(value) or value < 0 for _, value in open_positions)):
            return False, "input_risiko_tidak_valid"
        if self._cooldown_until is not None:
            if now_ts < self._cooldown_until:
                return False, "cooldown_aktif"
            self._cooldown_until = None
        if settings.one_position_per_pair and any(p == pair for p, _ in open_positions):
            return False, "sudah_ada_posisi_pair"
        if (
            settings.max_open_positions is not None
            and len(open_positions) >= settings.max_open_positions
        ):
            return False, "maks_posisi_terbuka"
        if settings.max_total_exposure_pct is not None and equity > 0:
            exposure = sum(value for _, value in open_positions)
            projected = exposure + candidate_quote
            if (not math.isfinite(projected)
                    or projected / equity * 100 > settings.max_total_exposure_pct
                    or (candidate_quote == 0
                        and projected / equity * 100 >= settings.max_total_exposure_pct)):
                return False, "maks_eksposur"
        if settings.daily_loss_limit_pct is not None and equity > 0:
            today = self._daily_pnl.get(self._day_key(now_ts), 0.0)
            if today <= -(settings.daily_loss_limit_pct / 100) * equity:
                return False, "batas_rugi_harian"
        return True, ""
