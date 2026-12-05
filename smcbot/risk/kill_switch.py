NONE = "none"
PAUSE_ENTRIES = "pause_entries"
FLATTEN_ALL = "flatten_all"


class KillSwitch:
    def __init__(self, repository=None):
        self._repo = repository
        self._state = NONE
        if repository is not None:
            state = repository.fetch_meta("kill_state")
            if state is not None:
                if state not in (NONE, PAUSE_ENTRIES, FLATTEN_ALL):
                    raise ValueError("kill_state tersimpan tidak valid")
                self._state = state

    def _set(self, state):
        if state != NONE:
            self._state = state
        if self._repo is not None:
            self._repo.set_meta("kill_state", state)
        self._state = state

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
            self._set(PAUSE_ENTRIES)

    def flatten_all(self) -> None:
        self._set(FLATTEN_ALL)

    def reset(self) -> None:
        self._set(NONE)
