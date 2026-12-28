"""Build a read-only performance view over P2.2 queue and driver evidence."""
from collections import Counter
from pathlib import Path
import sys
import json
import re

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from manai.metrics import checksum

PHASES = {"loading_s": "模型加载", "conditioning_s": "首帧及提示词编码",
          "sampling_s": "采样", "decoding_s": "解码", "packing_s": "封装"}
LIMITS = {"wan": 1500, "h3": 3600}


def load(path):
    try:
        return json.loads(path.read_text("utf-8-sig"))
    except (OSError, ValueError):
        return {}


def size(path):
    try:
        if path.is_file():
            return path.stat().st_size
        if path.is_dir():
            return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())
    except OSError:
        pass
    return None


def task(root, key, attempt, index, errors):
    uid = attempt["id"]
    if not re.fullmatch("[a-f0-9]{32}", uid):
        raise ValueError("任务编号无效")
    folder = root/uid
    job = load(folder/"job.json")
    worker = load(folder/"report.json")
    req = attempt["request"]
    metrics = job.get("performance", {})
    data = {name: metrics.get(name) for name in ("queue_s", "peak_gpu_mib", "min_available_mib", *PHASES)}
    for phase, value in worker.get("timings", {}).items():
        if phase in PHASES:
            data[phase] = value
    duration = job.get("seconds") if "kind" in req else attempt.get("elapsed_s")
    phase = worker.get("phase")
    if not phase or phase == "initializing":
        phase = job.get("phase") or key
    queue = data["queue_s"]
    model = req.get("model")
    limit = LIMITS.get(model)
    over = duration > limit if duration is not None and limit else None
    error = job.get("error") or errors.get((key, index+1))
    analysis = None
    if over:
        measured = [(data[k], label) for k, label in PHASES.items() if data[k] is not None]
        bottleneck = "阶段数据缺失，需复查工作日志"
        if measured:
            seconds, label = max(measured)
            bottleneck = f"最长已测阶段为{label} {seconds} 秒，需复查该阶段日志"
        analysis = f"执行超目标 {duration-limit:.3f} 秒。{bottleneck}。{error or ''}"
    output = folder if "kind" in req else root/attempt["file"]
    total = duration if "kind" not in req else (
        round(duration+queue, 3) if duration is not None and queue is not None else None)
    if duration is None and job.get("status") == "cancelled":
        total = queue
    shot, _, stage = key.partition(".")
    return dict(batch=root.name, shot=int(shot) if shot.isdigit() else None, stage=stage or key,
                id=uid, model=model, attempt=index+1, reason=attempt.get("reason"),
                status=job.get("status", attempt.get("status")), error=error,
                failure_phase=phase if error else None,
                execution_s=duration, total_s=total, disk_bytes=size(output),
                target_s=limit, over_target=over, analysis=analysis, **data)


def intact(path, digest):
    try:
        return checksum(path) == digest
    except OSError:
        return False


def diagnose(root, report):
    errors = {(e["stage"], e.get("attempt")): e["error"] for e in report.get("errors", [])}
    rows = []
    lost = set()
    for key, attempts in report["attempts"].items():
        previous = Counter()
        for index, item in enumerate(attempts):
            row = task(root, key, item, index, errors)
            row["retry"] = previous[row["model"]]
            previous[row["model"]] += 1
            rows.append(row)
            path = item.get("file")
            if path and ((item.get("sha256") and not intact(root/path, item["sha256"]))
                         or (rows[-1]["status"] == "success" and not (root/path).is_file())):
                lost.add(path)
    ids = {r["id"] for r in rows}
    orphan = [p.parent.name for p in root.glob("*/job.json") if p.parent.name not in ids]
    incidents = dict(oom=sum(bool(re.search(r"out of memory|OutOfMemory|显存不足|显存溢出",
                                             row["error"] or "", re.I)) for row in rows),
                     crashes=len(report.get("crashes", [])),
                     duplicates=len(rows)-len(ids)+len(report.get("duplicates", [])),
                     lost_assets=len(lost))
    return dict(batch=root.name, tasks=rows, incidents=incidents, damaged=sorted(lost),
                unassociated=orphan, errors=report.get("errors", []),
                units=dict(time="seconds", memory="MiB", disk="bytes", missing=None),
                scope="总耗时含排队，模型目标按单次执行计，不含排队。磁盘为任务目录或导出文件。"
                      "显存为 GPU 0 整卡采样。事件仅统计本批已记录证据，未关联任务单列。")
