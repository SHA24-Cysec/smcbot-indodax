from dataclasses import dataclass

from smcbot.settings.schema import (
    AppSettings,
    EntrySettings,
    ExitSettings,
    PairSettings,
    SmcSettings,
    StopSettings,
    TrailingSettings,
)

TF_SECONDS = {
    "1": 60,
    "5": 300,
    "15": 900,
    "30": 1800,
    "60": 3600,
    "240": 14400,
    "1D": 86400,
}


def tf_to_seconds(timeframe: str) -> int:
    if timeframe not in TF_SECONDS:
        raise ValueError(f"timeframe tidak dikenal: {timeframe}")
    return TF_SECONDS[timeframe]


def validate_fvg_timeframe(smc, chart_timeframe):
    if not smc.fvg_enabled or smc.fvg_timeframe is None:
        return
    chart, target = tf_to_seconds(chart_timeframe), tf_to_seconds(smc.fvg_timeframe)
    if target < chart or target % chart != 0:
        raise ValueError("FVG timeframe harus >= chart dan kelipatan utuh chart")


def smc_engine_kwargs(smc: SmcSettings, chart_timeframe: str | None = None) -> dict:
    if chart_timeframe is not None:
        validate_fvg_timeframe(smc, chart_timeframe)
    elif smc.fvg_enabled and smc.fvg_timeframe is not None:
        raise ValueError("timeframe chart diperlukan untuk validasi FVG")
    fvg_tf_seconds = None
    if smc.fvg_timeframe is not None:
        fvg_tf_seconds = tf_to_seconds(smc.fvg_timeframe)
    return {
        "chart_timeframe_seconds": tf_to_seconds(chart_timeframe) if chart_timeframe else None,
        "swing_length": smc.swing_length,
        "internal_length": smc.internal_length,
        "eq_bars": smc.eq_bars,
        "eq_threshold": smc.eq_threshold,
        "ob_volatility_source": smc.ob_volatility_source,
        "ob_mitigation": smc.ob_mitigation,
        "max_order_blocks": smc.max_order_blocks,
        "history_limit": smc.history_limit,
        "max_fvg_gaps": smc.max_fvg_gaps,
        "confluence_filter": smc.confluence_filter,
        "strict_parity": smc.strict_parity,
        "fvg_enabled": smc.fvg_enabled,
        "fvg_auto_threshold": smc.fvg_auto_threshold,
        "fvg_timeframe_seconds": fvg_tf_seconds,
        "mtf_levels_enabled": smc.mtf_levels_enabled,
        "levels_tz_offset_hours": smc.levels_tz_offset_hours,
    }


@dataclass(frozen=True)
class PairParams:
    pair: str
    timeframe: str
    risk_pct: float
    entry: EntrySettings
    stop: StopSettings
    trailing: TrailingSettings
    exit: ExitSettings


def effective_pair_params(settings: AppSettings, pair_cfg: PairSettings) -> PairParams:
    override = pair_cfg.override
    return PairParams(
        pair=pair_cfg.pair,
        timeframe=override.timeframe or pair_cfg.timeframe,
        risk_pct=override.risk_pct if override.risk_pct is not None else settings.risk.risk_pct,
        entry=override.entry or settings.entry,
        stop=override.stop or settings.stop,
        trailing=override.trailing or settings.trailing,
        exit=override.exit or settings.exit,
    )
