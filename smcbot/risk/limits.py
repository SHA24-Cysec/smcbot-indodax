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
    def __init__(self, settings: RiskSettings):
        self._settings = settings
        self._consecutive_losses = 0
        self._cooldown_until: int | None = None
        self._daily_pnl: dict[str, float] = {}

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
            total += float(pnl)
        self._daily_pnl[today] = total
        return total

    def on_trade_closed(self, now_ts: int, pnl: float) -> None:
        key = self._day_key(now_ts)
        self._daily_pnl[key] = self._daily_pnl.get(key, 0.0) + pnl
        if pnl < 0:
            self._consecutive_losses += 1
        else:
            self._consecutive_losses = 0
        threshold = self._settings.cooldown_after_losses
        if threshold is not None and self._consecutive_losses >= threshold:
            self._cooldown_until = now_ts + self._settings.cooldown_minutes * 60

    def check_entry(
        self,
        pair: str,
        now_ts: int,
        open_positions: list[tuple[str, float]],
        equity: float,
    ) -> tuple[bool, str]:
        settings = self._settings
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
            if exposure / equity * 100 >= settings.max_total_exposure_pct:
                return False, "maks_eksposur"
        if settings.daily_loss_limit_pct is not None and equity > 0:
            today = self._daily_pnl.get(self._day_key(now_ts), 0.0)
            if today <= -(settings.daily_loss_limit_pct / 100) * equity:
                return False, "batas_rugi_harian"
        return True, ""
