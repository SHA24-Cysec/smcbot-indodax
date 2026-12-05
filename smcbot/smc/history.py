"""Bounded storage with explicit absolute positive indices and end-relative negatives."""
from collections import deque
from itertools import islice


class HistoryWindow:
    def __init__(self, capacity):
        if type(capacity) is not int or capacity < 3:
            raise ValueError("history capacity minimal 3")
        self._data = deque(maxlen=capacity)
        self.end_index = 0

    @property
    def base_index(self):
        return self.end_index - len(self._data)

    def append(self, value):
        self._data.append(value)
        self.end_index += 1

    def __len__(self):
        return len(self._data)

    def __iter__(self):
        return iter(self._data)

    def __eq__(self, other):
        return list(self) == list(other)

    def __getitem__(self, key):
        base, end = self.base_index, self.end_index
        if isinstance(key, slice):
            if key.step not in (None, 1):
                raise ValueError("history slice step harus 1")
            start = base if key.start is None else key.start
            stop = end if key.stop is None else key.stop
            start = end + start if start < 0 else start
            stop = end + stop if stop < 0 else stop
            if start < base or stop > end:
                raise IndexError("history range sudah expired/belum tersedia")
            return list(islice(self._data, start - base, max(start, stop) - base))
        index = end + key if key < 0 else key
        if index < base or index >= end:
            raise IndexError("history index sudah expired/belum tersedia")
        return self._data[index - base]
