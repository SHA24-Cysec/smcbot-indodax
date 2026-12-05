"""Local lifetime ownership. Not a distributed exchange fencing token."""
import errno
import fcntl
import os
from pathlib import Path


class OwnershipError(RuntimeError):
    """Fail-closed acquisition error, retaining syscall errno without a path."""

    def __init__(self, operation, error):
        self.errno = error.errno
        self.operation = operation
        contention = operation == "acquire" and error.errno in (errno.EAGAIN, errno.EACCES)
        message = ("ownership sibuk; controller lain atau pelepasan lock belum selesai"
                   if contention else "ownership gagal pada sistem")
        super().__init__(f"{message} (operation={operation}, errno={error.errno})")


class OwnershipLock:
    def __init__(self, path: Path):
        self.fd = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        except OSError as exc:
            raise OwnershipError("open", exc) from exc
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BaseException as exc:
            try:
                os.close(fd)
            except OSError as cleanup:
                exc.add_note(f"ownership cleanup close failed: errno={cleanup.errno}")
            if isinstance(exc, OSError):
                raise OwnershipError("acquire", exc) from exc
            raise
        self.fd = fd

    def close(self):
        """Unlock after protected work; detach fd so close errors cannot retry it."""
        fd = self.fd
        if fd is None:
            return
        self.fd = None
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except BaseException as exc:
            try:
                os.close(fd)
            except OSError as cleanup:
                exc.add_note(f"ownership cleanup close failed: errno={cleanup.errno}")
            raise
        else:
            os.close(fd)
