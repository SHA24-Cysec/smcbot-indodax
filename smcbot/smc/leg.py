class LegDetector:
    def __init__(self, size: int):
        if size < 1:
            raise ValueError("size leg minimal 1")
        self.size = size
        self.leg = 0
        self._has_prev = False

    def update(self, highs: list[float], lows: list[float], bar_index: int) -> tuple[bool, bool]:
        prev = self.leg if self._has_prev else None
        size = self.size
        if bar_index >= size:
            window_high = max(highs[bar_index - size + 1 : bar_index + 1])
            window_low = min(lows[bar_index - size + 1 : bar_index + 1])
            if highs[bar_index - size] > window_high:
                self.leg = 0
            elif lows[bar_index - size] < window_low:
                self.leg = 1
        self._has_prev = True
        if prev is None:
            return False, False
        change = self.leg - prev
        return change == -1, change == 1
