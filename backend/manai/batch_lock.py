"""Process-lifetime locks for the custom acceptance driver and its GPU service."""
from contextlib import contextmanager
import os


@contextmanager
def exclusive(path):
    with path.open("a+b") as handle:
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError(f"验收服务已被占用：{path.name}") from exc
        yield
