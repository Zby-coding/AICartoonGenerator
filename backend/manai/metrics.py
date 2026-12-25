"""按阶段统计耗时、整卡显存、错误和重做。未知值保持为 null。"""
import subprocess
import threading


def read_mib(gpu: int) -> int | None:
    try:
        result = subprocess.run(
            ["nvidia-smi", f"--id={gpu}", "--query-gpu=memory.used",
             "--format=csv,noheader,nounits"], check=True, capture_output=True, timeout=4,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return int(result.stdout.strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


class Vram:
    def __init__(self, gpu: int):
        self.gpu = gpu
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._poll, daemon=True)
        self.count = 0
        self.peak = None
        self.baseline = None

    def sample(self):
        value = read_mib(self.gpu)
        if value is not None:
            self.count += 1
            self.peak = value if self.peak is None else max(self.peak, value)
        return value

    def _poll(self):
        while not self.stop.wait(0.5):
            self.sample()

    def __enter__(self):
        self.baseline = self.sample()
        if self.baseline is not None:
            self.thread.start()
        return self

    def __exit__(self, *args):
        self.stop.set()
        if self.thread.ident is not None:
            self.thread.join()
            self.sample()

    def result(self):
        return dict(gpu=self.gpu, baseline_mib=self.baseline, peak_mib=self.peak,
                    samples=self.count)


def execution_seconds(status: dict) -> float | None:
    timestamps = {event: data.get("timestamp") for event, data in status.get("messages", [])
                  if isinstance(data, dict)}
    start = timestamps.get("execution_start")
    end = timestamps.get("execution_success", timestamps.get("execution_error"))
    if isinstance(start, int) and isinstance(end, int) and end >= start:
        return (end - start) / 1000
    return None


def summarize(attempts: list) -> dict:
    failed = sum(a["status"] == "failed" for a in attempts)
    success = sum(a["status"] == "success" for a in attempts)
    cancelled = sum(a["status"] == "cancelled" for a in attempts)
    done = failed + success
    retries = sum(a["reason"] == "retry" for a in attempts)
    manual = sum(a["reason"] == "manual" for a in attempts)
    downstream = sum(a["reason"] == "downstream" for a in attempts)
    peaks = [a.get("vram", {}).get("peak_mib") for a in attempts]
    return dict(attempts=len(attempts), succeeded=success, failed=failed,
                unknown=len(attempts) - done - cancelled, cancelled=cancelled,
                failure_rate=round(failed / done, 6) if done else None,
                redo_count=retries + manual + downstream, retries=retries,
                manual_redos=manual, downstream_redos=downstream,
                elapsed_s=round(sum(a.get("elapsed_s", 0) for a in attempts), 3),
                peak_mib=max((p for p in peaks if p is not None), default=None))
