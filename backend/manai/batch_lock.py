"""Process locks for acceptance runs and local GPU inference."""
from contextlib import contextmanager
import errno
import os
from pathlib import Path
import time

from .comfy import Pending

if os.name == "nt":
    VIDEO_LOCK = Path(os.environ["PROGRAMDATA"]) / "ManAI" / "video-worker.lock"
else:
    VIDEO_LOCK = Path("/tmp/manai-video-worker.lock")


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
def _video_lock(*, wait):
    path = VIDEO_LOCK
    if os.name == "nt":
        path.parent.mkdir(exist_ok=True)
    try:
        with path.open("xb") as created:
            if os.name != "nt":
                os.fchmod(created.fileno(), 0o644)
    except FileExistsError:
        pass
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as handle:
        _acquire(handle, path, wait=wait)
        yield path.with_suffix(".pending")


@contextmanager
def video_worker(base):
    """Reserve the host before CUDA starts and expose the external job marker path."""
    with _video_lock(wait=True) as pending:
        if pending.exists():
            raise Pending(f"ComfyUI 视频任务待核验，请先核对队列和历史记录，详见 {pending}")
        yield pending


def clear_verified_video(client_id):
    """Call only after confirming the client's job has stopped in ComfyUI."""
    with _video_lock(wait=False) as pending:
        if not pending.exists():
            return
        if not client_id or f"client_id={client_id}" not in pending.read_text("utf-8").splitlines():
            raise Pending(f"ComfyUI 客户端与待核验记录不符，请重新核对 {pending}")
        pending.unlink()
