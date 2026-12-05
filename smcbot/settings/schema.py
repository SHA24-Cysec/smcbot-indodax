from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

PAIR_PATTERN = r"^[a-z0-9]+_idr$"

STABLECOIN_DEFAULT = (
    "usdt",
    "usdc",
    "usdp",
    "usds",
    "usde",
    "usdd",
    "usd1",
    "dai",
    "tusd",
    "gusd",
    "busd",
    "fdusd",
    "pyusd",
    "rlusd",
    "frax",
    "lusd",
    "susd",
    "eurt",
    "eurs",
    "eurc",
    "aeur",
    "xsgd",
    "xidr",
    "idrt",
    "idrx",
    "bidr",
)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True, allow_inf_nan=False)


class SmcSettings(StrictModel):
    swing_length: int = Field(default=50, ge=10, le=500)
    internal_length: int = Field(default=5, ge=2, le=100)
    eq_bars: int = Field(default=3, ge=1, le=50)
    eq_threshold: float = Field(default=0.1, ge=0.0, le=0.5)
    ob_volatility_source: Literal["atr", "range"] = "atr"
    ob_mitigation: Literal["close", "highlow"] = "close"
    max_order_blocks: int = Field(default=100, ge=1, le=1000)
    history_limit: int = Field(default=10000, ge=501, le=100000)
    max_fvg_gaps: int = Field(default=1000, ge=1, le=10000)
    confluence_filter: bool = False
    fvg_enabled: bool = False
    fvg_auto_threshold: bool = True
    fvg_extend_bars: int = Field(default=1, ge=0, le=500)
    fvg_timeframe: Literal["1", "5", "15", "30", "60", "240", "1D"] | None = None
    mtf_levels_enabled: bool = False
    levels_tz_offset_hours: int = Field(default=7, ge=-12, le=14)
    strict_parity: bool = True


class HeikinAshiFilterSettings(StrictModel):
    enabled: bool = False
    mode: Literal["bullish", "strong"] = "strong"
    min_consecutive: int = Field(default=1, ge=1, le=10)


class EntryFilterSettings(StrictModel):
    require_swing_trend_bullish: bool = False
    require_discount_zone: bool = False
    require_unmitigated_fvg: bool = False
    fvg_max_distance_pct: float = Field(default=1.0, gt=0.0, le=50.0)
    min_volume_quote: float | None = Field(default=None, gt=0.0)
    max_spread_pct: float | None = Field(default=None, gt=0.0, le=10.0)
    trading_hours_utc: str | None = None
    heikin_ashi: HeikinAshiFilterSettings = Field(default_factory=HeikinAshiFilterSettings)

    @field_validator("trading_hours_utc")
    @classmethod
    def _check_hours(cls, v: str | None) -> str | None:
        if v is None:
            return v
        parts = v.split("-")
        if len(parts) != 2:
            raise ValueError("format jam trading harus HH:MM-HH:MM dalam UTC")
        for part in parts:
            hh_mm = part.split(":")
            if len(hh_mm) != 2:
                raise ValueError("format jam trading harus HH:MM-HH:MM dalam UTC")
            hh, mm = int(hh_mm[0]), int(hh_mm[1])
            if not (0 <= hh <= 23 and 0 <= mm <= 59):
                raise ValueError("jam trading di luar rentang valid")
        return v


class EntrySettings(StrictModel):
    profiles: list[Literal["structure_break", "ob_retest", "mtf_confirm"]] = Field(
        default_factory=lambda: ["mtf_confirm"], min_length=1
    )
    structure_level: Literal["swing", "internal", "both"] = "internal"
    mtf_confirm_choch_window: int = Field(default=10, ge=1, le=500)
    ob_retest_confirmation: Literal["bullish_close", "bos_internal"] = "bullish_close"
    filters: EntryFilterSettings = Field(default_factory=EntryFilterSettings)
    higher_timeframe: str | None = None


class StopSettings(StrictModel):
    source: Literal["order_block", "structure"] = "order_block"
    atr_buffer_k: float = Field(default=0.5, ge=0.0, le=10.0)
    max_sl_pct: float | None = Field(default=None, gt=0.0, le=100.0)


class TrailingSettings(StrictModel):
    activation_r: float = Field(default=1.0, gt=0.0, le=100.0)
    mode: Literal["structure", "atr", "percent"] = "structure"
    atr_k: float = Field(default=1.5, gt=0.0, le=20.0)
    percent: float = Field(default=1.0, gt=0.0, le=50.0)


class ExitSettings(StrictModel):
    on_bearish_swing_choch: bool = False
    time_stop_bars: int | None = Field(default=None, ge=1)
    take_profit_r: float | None = Field(default=None, gt=0.0)


class RiskSettings(StrictModel):
    risk_pct: float = Field(default=1.0, gt=0.0, le=100.0)
    warn_above_pct: float = Field(default=5.0, gt=0.0, le=100.0)
    max_open_positions: int | None = Field(default=None, ge=1)
    max_total_exposure_pct: float | None = Field(default=None, gt=0.0, le=100.0)
    daily_loss_limit_pct: float | None = Field(default=None, gt=0.0, le=100.0)
    cooldown_after_losses: int | None = Field(default=None, ge=1)
    cooldown_minutes: int = Field(default=60, ge=1)
    one_position_per_pair: bool = False
    max_spread_pct: float | None = Field(default=None, gt=0.0, le=10.0)
    min_depth_multiple: float | None = Field(default=None, gt=0.0, le=100.0)
    depth_window_pct: float = Field(default=0.5, gt=0.0, le=10.0)


class PaperSettings(StrictModel):
    initial_balance_idr: float = Field(default=10_000_000.0, gt=0.0)
    fee_pct_taker: float = Field(default=0.2, ge=0.0, le=5.0)
    fee_pct_maker: float = Field(default=0.1, ge=0.0, le=5.0)
    slippage_pct: float = Field(default=0.05, ge=0.0, le=5.0)


class ExecutionSettings(StrictModel):
    order_type: Literal["limit", "market"] = "limit"
    limit_timeout_sec: int = Field(default=30, ge=1, le=3600)
    limit_timeout_action: Literal["cancel_replace", "market"] = "cancel_replace"
    max_replace_attempts: int = Field(default=3, ge=0, le=20)
    price_poll_interval_sec: float = Field(default=5.0, ge=0.5, le=300.0)
    candle_poll_interval_sec: float = Field(default=20.0, ge=1.0, le=600.0)
    recv_window_ms: int = Field(default=5000, ge=1000, le=60000)
    deadman_switch_enabled: bool = True
    deadman_countdown_ms: int = Field(default=60000, ge=10000, le=600000)
    heartbeat_interval_sec: int = Field(default=30, ge=5, le=300)
    paper: PaperSettings = Field(default_factory=PaperSettings)


class TelegramSettings(StrictModel):
    enabled: bool = False
    chat_id: str | None = None


KUNCI_SCANNER_LAMA = ("top_n", "refresh_minutes")


class ScannerSettings(StrictModel):
    enabled: bool = False
    scan_interval_seconds: int = Field(default=60, ge=15, le=3600)
    pump_window_minutes: int = Field(default=15, ge=1, le=1440)
    pump_min_gain_pct: float = Field(default=3.0, gt=0.0, le=100.0)
    pump_min_volume_multiple: float = Field(default=3.0, gt=0.0, le=1000.0)
    pump_max_gain_24h_pct: float = Field(default=30.0, ge=0.0, le=1000.0)
    min_volume_idr_24h: float = Field(default=1_000_000_000.0, ge=0.0)
    timeframe: Literal["1", "5", "15", "30", "60", "240", "1D"] = "15"
    pump_release_after_scans: int = Field(default=5, ge=1, le=1000)
    pump_cooldown_minutes: int = Field(default=30, ge=0, le=1440)
    pump_start_concurrency: int = Field(default=3, ge=1, le=50)
    max_active_pairs: int = Field(default=32, ge=1, le=1000)
    exclude_coins: list[str] = Field(default_factory=lambda: list(STABLECOIN_DEFAULT))
    exclude_pairs: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _tolak_kunci_lama(cls, data: object) -> object:
        if isinstance(data, dict):
            lama = [k for k in KUNCI_SCANNER_LAMA if k in data]
            if lama:
                raise ValueError(
                    f"kunci scanner {', '.join(sorted(lama))} sudah dihapus: watchlist "
                    "otomatis sekarang berbasis kenaikan 24H. Hapus kunci itu "
                    "lalu pakai scan_interval_seconds dan pump_min_gain_pct (24H); lihat "
                    "README bagian migrasi scanner"
                )
        return data

    @field_validator("exclude_coins", "exclude_pairs")
    @classmethod
    def _lowercase(cls, v: list[str]) -> list[str]:
        return [item.strip().lower() for item in v if item.strip()]

    @model_validator(mode="after")
    def _rentang_gain_24h(self) -> "ScannerSettings":
        """Daily selection uses existing gain keys; old window/ratio keys are inert."""
        if self.pump_max_gain_24h_pct < self.pump_min_gain_pct:
            raise ValueError("pump_max_gain_24h_pct harus >= pump_min_gain_pct (basis 24h)")
        return self


class PairOverride(StrictModel):
    risk_pct: float | None = Field(default=None, gt=0.0, le=100.0)
    timeframe: Literal["1", "5", "15", "30", "60", "240", "1D"] | None = None
    entry: EntrySettings | None = None
    stop: StopSettings | None = None
    trailing: TrailingSettings | None = None
    exit: ExitSettings | None = None


class PairSettings(StrictModel):
    pair: str = Field(pattern=PAIR_PATTERN)
    timeframe: Literal["1", "5", "15", "30", "60", "240", "1D"] = "15"
    enabled: bool = True
    override: PairOverride = Field(default_factory=PairOverride)


class AppSettings(StrictModel):
    mode: Literal["paper", "live"] = "paper"
    data_dir: str = "./data"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    pairs: list[PairSettings] = Field(default_factory=list)
    scanner: ScannerSettings = Field(default_factory=ScannerSettings)
    smc: SmcSettings = Field(default_factory=SmcSettings)
    entry: EntrySettings = Field(default_factory=EntrySettings)
    stop: StopSettings = Field(default_factory=StopSettings)
    trailing: TrailingSettings = Field(default_factory=TrailingSettings)
    exit: ExitSettings = Field(default_factory=ExitSettings)
    risk: RiskSettings = Field(default_factory=RiskSettings)
    execution: ExecutionSettings = Field(default_factory=ExecutionSettings)
    telegram: TelegramSettings = Field(default_factory=TelegramSettings)

    @field_validator("pairs")
    @classmethod
    def _unique_pairs(cls, v: list[PairSettings]) -> list[PairSettings]:
        names = [p.pair for p in v]
        if len(names) != len(set(names)):
            raise ValueError("pair duplikat di daftar pairs")
        return v

    @model_validator(mode="after")
    def _butuh_sumber_pair(self) -> "AppSettings":
        from smcbot.settings.resolve import effective_pair_params, validate_fvg_timeframe
        for pair in self.pairs:
            if pair.enabled:
                validate_fvg_timeframe(self.smc, effective_pair_params(self, pair).timeframe)
        if self.scanner.enabled:
            validate_fvg_timeframe(self.smc, self.scanner.timeframe)
        if not self.pairs and not self.scanner.enabled:
            raise ValueError(
                "daftar pairs kosong dan scanner.enabled false, tiada pair untuk dipantau"
            )
        return self
