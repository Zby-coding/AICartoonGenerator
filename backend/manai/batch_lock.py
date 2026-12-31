"""Process locks for acceptance runs and local GPU inference."""
from contextlib import contextmanager
import errno
import os
from pathlib import Path
import time


def _acquire(handle, path, *, wait):
    handle.seek(0)
    while True:
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except OSError as exc:
            if exc.errno not in (errno.EAGAIN, errno.EACCES):
                raise
            if not wait:
                raise ValueError(f"验收服务已被占用：{path.name}") from exc
            time.sleep(.25)


@contextmanager
def exclusive(path, *, wait=False):
    with path.open("a+b") as handle:
        _acquire(handle, path, wait=wait)
        yield


@contextmanager
def video_worker(base):
    """Lock one persistent file across worktrees and service accounts before CUDA starts."""
    if os.name == "nt":
        directory = Path(os.environ["PROGRAMDATA"]) / "ManAI"
        directory.mkdir(exist_ok=True)
        path = directory / "video-worker.lock"
    else:
        path = Path("/tmp/manai-video-worker.lock")
    try:
        with path.open("xb") as created:
            if os.name != "nt":
                os.fchmod(created.fileno(), 0o644)
    except FileExistsError:
        pass
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as handle:
        _acquire(handle, path, wait=True)
        yield
