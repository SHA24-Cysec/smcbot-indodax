from smcbot.smc.model import BEARISH, BULLISH, FairValueGap


class FvgTracker:
    def __init__(self, auto_threshold: bool = True, timeframe_seconds: int | None = None):
        if timeframe_seconds is not None and timeframe_seconds < 60:
            raise ValueError("timeframe FVG minimal 60 detik")
        self.gaps: list[FairValueGap] = []
        self._auto = auto_threshold
        self._tf_sec = timeframe_seconds
        self._cum = 0.0
        self._htf: list[tuple[float, float, float, float, int]] = []
        self._bucket: int | None = None
        self._cur: list[float] | None = None

    def mitigate(self, high: float, low: float) -> list[FairValueGap]:
        removed: list[FairValueGap] = []
        index = 0
        while index < len(self.gaps):
            gap = self.gaps[index]
            if (gap.bias == BULLISH and low < gap.bottom) or (
                gap.bias == BEARISH and high > gap.top
            ):
                removed.append(gap)
                self.gaps.pop(index)
            index += 1
        return removed

    def detect(
        self,
        opens: list[float],
        highs: list[float],
        lows: list[float],
        closes: list[float],
        times: list[int],
        bar_index: int,
    ) -> list[FairValueGap]:
        if self._tf_sec is None:
            return self._detect_chart(opens, highs, lows, closes, times, bar_index)
        return self._detect_htf(opens, highs, lows, closes, times, bar_index)

    def _threshold(self, delta_percent: float, new_timeframe: bool, bar_index: int) -> float:
        self._cum += abs(delta_percent) if new_timeframe else 0.0
        if not self._auto:
            return 0.0
        if bar_index <= 0:
            return float("nan")
        return self._cum / bar_index * 2

    def _detect_chart(self, opens, highs, lows, closes, times, t) -> list[FairValueGap]:
        new_timeframe = t >= 1
        delta_percent = 0.0
        if new_timeframe:
            delta_percent = (closes[t - 1] - opens[t - 1]) / (opens[t - 1] * 100)
        threshold = self._threshold(delta_percent, new_timeframe, t)
        created: list[FairValueGap] = []
        if t >= 2 and new_timeframe:
            gap_up = lows[t] > highs[t - 2] and closes[t - 1] > highs[t - 2]
            gap_down = highs[t] < lows[t - 2] and closes[t - 1] < lows[t - 2]
            if gap_up and delta_percent > threshold:
                gap = FairValueGap(lows[t], highs[t - 2], BULLISH, times[t])
                self.gaps.insert(0, gap)
                created.append(gap)
            if gap_down and -delta_percent > threshold:
                gap = FairValueGap(highs[t], lows[t - 2], BEARISH, times[t])
                self.gaps.insert(0, gap)
                created.append(gap)
        return created

    def _detect_htf(self, opens, highs, lows, closes, times, t) -> list[FairValueGap]:
        bucket = times[t] // self._tf_sec
        new_timeframe = False
        if self._bucket is None:
            self._bucket = bucket
            self._cur = [opens[t], highs[t], lows[t], closes[t], times[t]]
        elif bucket != self._bucket:
            self._htf.append(tuple(self._cur))
            self._bucket = bucket
            self._cur = [opens[t], highs[t], lows[t], closes[t], times[t]]
            new_timeframe = True
        else:
            self._cur[1] = max(self._cur[1], highs[t])
            self._cur[2] = min(self._cur[2], lows[t])
            self._cur[3] = closes[t]
        delta_percent = 0.0
        if new_timeframe and len(self._htf) >= 2:
            last = self._htf[-2]
            delta_percent = (last[3] - last[0]) / (last[0] * 100)
        threshold = self._threshold(delta_percent, new_timeframe, t)
        created: list[FairValueGap] = []
        if new_timeframe and len(self._htf) >= 3:
            current = self._htf[-1]
            last = self._htf[-2]
            last2 = self._htf[-3]
            if current[2] > last2[1] and last[3] > last2[1] and delta_percent > threshold:
                gap = FairValueGap(current[2], last2[1], BULLISH, current[4])
                self.gaps.insert(0, gap)
                created.append(gap)
            if current[1] < last2[2] and last[3] < last2[2] and -delta_percent > threshold:
                gap = FairValueGap(current[1], last2[2], BEARISH, current[4])
                self.gaps.insert(0, gap)
                created.append(gap)
        return created
