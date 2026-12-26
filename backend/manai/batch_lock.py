"""Process-lifetime locks for the custom acceptance driver and its GPU service."""
from contextlib import contextmanager
import errno
import os
import time


@contextmanager
def exclusive(path, *, wait=False):
    with path.open("a+b") as handle:
        handle.seek(0)
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if exc.errno not in (errno.EAGAIN, errno.EACCES):
                    raise
                if not wait:
                    raise ValueError(f"验收服务已被占用：{path.name}") from exc
                time.sleep(.25)
        yield
