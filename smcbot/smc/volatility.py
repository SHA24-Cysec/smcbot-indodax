import math


class AtrCalculator:
    def __init__(self, length: int):
        if length < 1:
            raise ValueError("panjang ATR minimal 1")
        self.length = length
        self._count = 0
        self._sum = 0.0
        self._value = math.nan
        self._prev_close = math.nan

    def update(self, high: float, low: float, close: float) -> float:
        if math.isnan(self._prev_close):
            tr = high - low
        else:
            tr = max(
                high - low,
                abs(high - self._prev_close),
                abs(low - self._prev_close),
            )
        self._prev_close = close
        self._count += 1
        if self._count < self.length:
            self._sum += tr
        elif self._count == self.length:
            self._sum += tr
            self._value = self._sum / self.length
        else:
            self._value = (self._value * (self.length - 1) + tr) / self.length
        return self._value

    @property
    def value(self) -> float:
        return self._value


class CumulativeMeanRange:
    def __init__(self):
        self._cum = 0.0
        self._prev_close = math.nan
        self._bar_index = -1
        self._value = math.nan

    def update(self, high: float, low: float, close: float) -> float:
        self._bar_index += 1
        if not math.isnan(self._prev_close):
            self._cum += max(
                high - low,
                abs(high - self._prev_close),
                abs(low - self._prev_close),
            )
        self._prev_close = close
        if self._bar_index > 0:
            self._value = self._cum / self._bar_index
        return self._value

    @property
    def value(self) -> float:
        return self._value
