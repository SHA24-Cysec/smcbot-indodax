import math

from smcbot.smc.model import TrailingExtremes, Zones


def update_trailing(trailing: TrailingExtremes, high: float, low: float, bar_time: int) -> None:
    if not math.isnan(trailing.top):
        trailing.top = max(high, trailing.top)
        if trailing.top == high:
            trailing.last_top_time = bar_time
    if not math.isnan(trailing.bottom):
        trailing.bottom = min(low, trailing.bottom)
        if trailing.bottom == low:
            trailing.last_bottom_time = bar_time


def compute_zones(trailing: TrailingExtremes) -> Zones | None:
    if math.isnan(trailing.top) or math.isnan(trailing.bottom):
        return None
    return Zones(
        premium_top=trailing.top,
        premium_bottom=0.95 * trailing.top + 0.05 * trailing.bottom,
        equilibrium_top=0.525 * trailing.top + 0.475 * trailing.bottom,
        equilibrium_bottom=0.525 * trailing.bottom + 0.475 * trailing.top,
        discount_top=0.95 * trailing.bottom + 0.05 * trailing.top,
        discount_bottom=trailing.bottom,
    )
