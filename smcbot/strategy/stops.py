import math

from smcbot.strategy.model import CostContext


def compute_initial_stop(
    entry_price: float,
    source: str,
    ob_low: float | None,
    internal_low: float,
    swing_low: float,
    atr: float,
    buffer_k: float,
) -> tuple[float | None, str]:
    base = None
    label = ""
    if source == "order_block" and ob_low is not None and ob_low < entry_price:
        base = ob_low
        label = "order_block"
    if base is None:
        if not math.isnan(internal_low) and internal_low < entry_price:
            base = internal_low
            label = "internal_low"
        elif not math.isnan(swing_low) and swing_low < entry_price:
            base = swing_low
            label = "swing_low"
    if base is None:
        return None, "tanpa_level_dasar"
    buffer = 0.0
    if buffer_k > 0:
        if math.isnan(atr):
            return None, "atr_belum_siap"
        buffer = buffer_k * atr
    stop = base - buffer
    if stop <= 0:
        return None, "stop_tidak_positif"
    return stop, label


def validate_stop(
    entry_price: float,
    stop_price: float,
    cost: CostContext,
    max_sl_pct: float | None,
) -> tuple[bool, str]:
    if stop_price >= entry_price:
        return False, "stop_di_atas_entry"
    distance_pct = (entry_price - stop_price) / entry_price * 100
    if distance_pct <= cost.round_trip_pct:
        return False, "jarak_sl_di_bawah_biaya"
    if max_sl_pct is not None and distance_pct > max_sl_pct:
        return False, "jarak_sl_melebihi_batas"
    return True, ""
