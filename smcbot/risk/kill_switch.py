NONE = "none"
PAUSE_ENTRIES = "pause_entries"
FLATTEN_ALL = "flatten_all"


class KillSwitch:
    def __init__(self):
        self._state = NONE

    @property
    def state(self) -> str:
        return self._state

    @property
    def entries_blocked(self) -> bool:
        return self._state in (PAUSE_ENTRIES, FLATTEN_ALL)

    @property
    def flatten_requested(self) -> bool:
        return self._state == FLATTEN_ALL

    def pause_entries(self) -> None:
        if self._state == NONE:
            self._state = PAUSE_ENTRIES

    def flatten_all(self) -> None:
        self._state = FLATTEN_ALL

    def reset(self) -> None:
        self._state = NONE
