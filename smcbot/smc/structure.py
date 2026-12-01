import math


def confluence_bars(
    open_: float,
    high: float,
    low: float,
    close: float,
    filter_enabled: bool,
    strict_parity: bool,
) -> tuple[bool, bool]:
    if not filter_enabled:
        return True, True
    upper = high - max(close, open_)
    if strict_parity:
        reference = min(close, open_ - low)
    else:
        reference = min(close, open_) - low
    return upper > reference, upper < reference


def crossed_over(close: float, prev_close: float, level: float, prev_level: float) -> bool:
    if math.isnan(close) or math.isnan(prev_close) or math.isnan(level) or math.isnan(prev_level):
        return False
    return close > level and prev_close <= prev_level


def crossed_under(close: float, prev_close: float, level: float, prev_level: float) -> bool:
    if math.isnan(close) or math.isnan(prev_close) or math.isnan(level) or math.isnan(prev_level):
        return False
    return close < level and prev_close >= prev_level
