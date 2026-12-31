from contextlib import contextmanager
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time
import uuid


@dataclass
class Result:
    code: int
    stdout: str
    stderr: str
    seconds: float
    usage: dict
    timed_out: bool


class UnsafeProcessError(RuntimeError):
    """The controller must pause until the previous process tree is accounted for."""


def _object(text):
    if text.lstrip().startswith("{"):
        try:
            value = json.loads(text)
        except (ValueError, RecursionError):
            return None
        if isinstance(value, dict):
            return value


def claude_text(result: Result) -> str:
    if result.code or result.timed_out:
        raise ValueError(f"Claude command failed (code {result.code})")
    document = _object(result.stdout)
    if document is None:
        return result.stdout
    if document.get("is_error") or document.get("subtype", "success") != "success":
        raise ValueError(f"Claude error: {document.get('result')}")
    if not isinstance(document.get("result"), str):
        raise ValueError("Missing Claude result text")
    return document["result"]


def usage_from_stdout(stdout):
    token_keys = ("input_tokens", "output_tokens", "cached_input_tokens")
    totals = dict.fromkeys((*token_keys, "cost_usd"))
    document = _object(stdout)
    events = [document] if document else map(_object, stdout.splitlines())
    for event in events:
        if not event or event.get("type") not in ("turn.completed", "result", None):
            continue
        cost = event.get("total_cost_usd")
        if type(cost) in (int, float) and 0 <= cost < math.inf:
            totals["cost_usd"] = cost
        usage = event.get("usage")
        if not isinstance(usage, dict):
            continue
        for key in token_keys:
            value = usage.get(key)
            if key == "cached_input_tokens" and value is None:
                value = usage.get("cache_read_input_tokens")
            if type(value) is int and value >= 0:
                totals[key] = (totals[key] or 0) + value
    return totals


def _save(log, record):
    temporary = Path(f"{log}.json.tmp")
    temporary.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    temporary.replace(f"{log}.json")


if os.name == "nt":
    import ctypes
    from ctypes.wintypes import DWORD, HANDLE

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = HANDLE
    kernel.OpenJobObjectW.restype = HANDLE
    kernel.GetCurrentProcess.restype = HANDLE
    JOB_OBJECT_ASSIGN_PROCESS = 1
    JOB_OBJECT_QUERY = 4
    JOB_OBJECT_BASIC_ACCOUNTING_INFORMATION = 1

    class _Accounting(ctypes.Structure):
        _fields_ = [
            ("times", ctypes.c_int64 * 4),
            ("page_faults", DWORD),
            ("total", DWORD),
            ("active", DWORD),
            ("terminated", DWORD),
        ]

    if __name__ == "__main__":
        job = HANDLE(kernel.OpenJobObjectW(JOB_OBJECT_ASSIGN_PROCESS, False, sys.argv[1]))
        if not job or not kernel.AssignProcessToJobObject(job, HANDLE(kernel.GetCurrentProcess())):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            sys.exit(subprocess.call(
                sys.argv[2:], stdin=sys.stdin, stdout=sys.stdout, stderr=sys.stderr,
            ))
        except OSError as error:
            sys.stderr.buffer.write(f"{error}\n".encode("utf-8"))
            sys.exit(127)


@contextmanager
def _job(record, *, create=False):
    name = record.get("job")
    if os.name == "posix" and name is None:
        yield None
        return
    if os.name != "nt" or not isinstance(name, str) or not re.fullmatch(r"agent-loop-[0-9a-f]{32}", name):
        raise UnsafeProcessError("Cannot verify this process tree on the current system")
    if create:
        handle = kernel.CreateJobObjectW(None, name)
    else:
        handle = kernel.OpenJobObjectW(JOB_OBJECT_QUERY, False, name)
    if not handle:
        error = ctypes.get_last_error()
        if not create and error == 2:
            yield None
            return
        raise ctypes.WinError(error)
    try:
        yield HANDLE(handle)
    finally:
        kernel.CloseHandle(HANDLE(handle))


def _running(pid, job):
    if os.name == "nt":
        if job is None:
            return False
        info = _Accounting()
        if not kernel.QueryInformationJobObject(
            job, JOB_OBJECT_BASIC_ACCOUNTING_INFORMATION, ctypes.byref(info), ctypes.sizeof(info), None
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        return info.active > 0
    try:
        os.killpg(pid, 0)
    except ProcessLookupError:
        return False
    return True


def process_exited(pid: int) -> bool:
    if type(pid) is not int or not 0 < pid <= 0xFFFFFFFF:
        return False
    if os.name == "nt":
        import _winapi

        try:
            handle = _winapi.OpenProcess(_winapi.SYNCHRONIZE, False, pid)
        except OSError as error:
            return error.winerror == 87
        try:
            return _winapi.WaitForSingleObject(handle, 0) == _winapi.WAIT_OBJECT_0
        finally:
            _winapi.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except OSError:
        return False
    return False


def active(log: Path) -> bool:
    try:
        record = json.loads(Path(f"{log}.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False
    except (OSError, ValueError) as error:
        raise UnsafeProcessError(f"Cannot read {log}.json: {error}") from error
    if not isinstance(record, dict):
        raise UnsafeProcessError(f"Invalid record in {log}.json")
    if record.get("finished_at") and type(record.get("code")) is int:
        return False
    pid = record.get("pid")
    if type(pid) is not int or pid <= 0:
        raise UnsafeProcessError(f"Missing or invalid PID in {log}.json")
    try:
        with _job(record) as job:
            return _running(pid, job) or not process_exited(pid)
    except (OSError, OverflowError) as error:
        raise UnsafeProcessError(f"Cannot check process {pid}: {error}") from error


def _wait(process, job, record, timeout):
    try:
        process.wait(timeout)
    except subprocess.TimeoutExpired:
        record["timed_out"] = True
        if job is not None:
            process.kill()
            if not kernel.TerminateJobObject(job, 124):
                raise ctypes.WinError(ctypes.get_last_error())
        else:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        process.wait(timeout=3)
    deadline = time.monotonic() + (3 if record["timed_out"] else 0.1)
    while _running(process.pid, job):
        if time.monotonic() >= deadline:
            raise UnsafeProcessError(f"Descendants of {process.pid} are still running")
        time.sleep(0.02)


def execute(argv, cwd: Path, *, input_text="", log: Path, timeout: float, sha="", env=None) -> Result:
    if active(log):
        raise UnsafeProcessError(f"Execution still active: {log}.json")
    log.parent.mkdir(parents=True, exist_ok=True)
    argv = [os.fspath(arg) for arg in argv]
    prompt = Path(f"{log}.prompt.txt")
    if input_text:
        prompt.write_bytes(input_text.encode("utf-8"))
    stdout = Path(f"{log}.stdout.log")
    stderr = Path(f"{log}.stderr.log")
    environment = dict(os.environ if env is None else env)
    environment.setdefault("PYTHONUTF8", "1")
    start = time.monotonic()
    record = {
        "argv": argv, "cwd": str(cwd), "sha": sha, "started_at": time.time(), "timed_out": False,
    }
    if os.name == "nt":
        record["job"] = "agent-loop-" + uuid.uuid4().hex
        argv = [sys.executable, "-I", "-B", __file__, record["job"], *argv]
    unsafe = None
    with (
        open(prompt if input_text else os.devnull, "rb") as source,
        stdout.open("wb") as output,
        stderr.open("wb") as diagnostic,
        _job(record, create=True) as job,
    ):
        _save(log, record)
        try:
            process = subprocess.Popen(
                argv, cwd=cwd, stdin=source, stdout=output, stderr=diagnostic,
                env=environment, start_new_session=os.name == "posix",
            )
        except OSError as error:
            diagnostic.write(f"{error}\n".encode("utf-8"))
            code = 127
        else:
            record["pid"] = process.pid
            try:
                _save(log, record)
                _wait(process, job, record, timeout)
                code = process.returncode
            except (OSError, subprocess.TimeoutExpired, UnsafeProcessError) as error:
                unsafe = error
    seconds = time.monotonic() - start
    body = stdout.read_text(encoding="utf-8", errors="replace")
    usage = usage_from_stdout(body)
    record.update(seconds=seconds, usage=usage)
    if unsafe is not None:
        record["unsafe"] = str(unsafe)
        _save(log, record)
        raise UnsafeProcessError(f"Check {log}.json: {unsafe}") from unsafe
    record.update(code=code, finished_at=time.time())
    _save(log, record)
    return Result(
        code, body, stderr.read_text(encoding="utf-8", errors="replace"),
        seconds, usage, record["timed_out"],
    )
