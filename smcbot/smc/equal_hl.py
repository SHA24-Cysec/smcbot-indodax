import math


def is_equal_level(
    previous_level: float, new_level: float, threshold: float, atr: float
) -> bool:
    if math.isnan(previous_level) or math.isnan(new_level) or math.isnan(atr):
        return False
    return abs(previous_level - new_level) < threshold * atr
