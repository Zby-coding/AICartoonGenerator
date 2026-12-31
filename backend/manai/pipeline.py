"""单机、单镜、串行执行。每次尝试使用单独的目录，重做保留历史。"""
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
import time
from uuid import uuid4

from .batch_lock import video_worker
from .comfy import Cancelled, Comfy, GenerationError, Pending, SubmissionRejected, resolve_models
from .graphs import FRAMES, STAGES, make_graph, prompts
from .media import check_encoder, encode, verify_image
from .metrics import Vram, execution_seconds, summarize


def save(path: Path, data: dict):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def read(path: Path):
    return json.loads(path.read_text("utf-8-sig"))


def plan(spec: dict, root: Path):
    root.mkdir(parents=True, exist_ok=False)
    save(root / "job.json", spec)
    save(root / "prompts.json", prompts(spec))
    for i, stage in enumerate(STAGES):
        image = STAGES[i-1] + ".png" if i else None
        graph = make_graph(spec, stage, (spec["seed"] + i) % 2**63, image)
        save(root / f"{stage}.json", graph)


def new_run(spec: dict, parent: Path) -> Path:
    key = datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:8]
    root = parent / key
    root.mkdir(parents=True, exist_ok=False)
    save(root / "job.json", spec)
    save(root / "prompts.json", prompts(spec))
    save(root / "report.json", dict(run_id=key, selected={}, attempts=[], summary=summarize([])))
    return root


def dimensions(spec, stage):
    return (640, 640) if stage == "character" else (spec["width"], spec["height"])


def source_for(root, spec, stage, selected):
    if stage == "character":
        return None
    previous = STAGES[STAGES.index(stage) - 1]
    if previous not in selected:
        raise ValueError(f"缺少上游产物，请从 {previous} 或更早阶段重做")
    source = (root / selected[previous]).resolve()
    if not source.is_relative_to(root.resolve()):
        raise ValueError("上游文件须位于本次任务目录内")
    verify_image(source, *dimensions(spec, previous))
    return source


def collect(api, record, spec, folder, attempt):
    stage = attempt["stage"]
    images = record.get("outputs", {}).get("save", {}).get("images", [])
    expected = FRAMES if stage == "video" else 1
    if len(images) != expected:
        raise GenerationError(f"{stage} 预期 {expected} 帧，实际 {len(images)} 帧")
    size = dimensions(spec, stage)
    try:
        if stage != "video":
            target = folder / f"{stage}.png"
            api.download(images[0], target)
            verify_image(target, *size)
        else:
            target = folder / "shot.mp4"
            with tempfile.TemporaryDirectory(dir=folder) as temp:
                for index, image in enumerate(images):
                    api.download(image, Path(temp) / f"{index:03d}.png")
                attempt["media"] = encode(Path(temp), target, *size)
        return target
    except ValueError as exc:
        raise GenerationError(str(exc)) from exc


def _record_video_job(evidence, **fields):
    for key, value in fields.items():
        evidence.write(f"{key}={value}\n")
    evidence.flush()
    os.fsync(evidence.fileno())


@contextmanager
def _comfy_video(api, folder):
    with video_worker(folder) as pending:
        try:
            with pending.open("x", encoding="utf-8") as evidence:
                _record_video_job(evidence, pid=os.getpid(), port=api.port, client_id=api.client_id,
                                  workflow=folder.resolve() / "workflow.json")
                yield evidence
        except Pending as exc:
            raise Pending(f"{exc}，视频任务待核验，详见 {pending}") from exc
        except (Cancelled, GenerationError, SubmissionRejected):
            pending.unlink()
            raise
        else:
            pending.unlink()


def generate(api, spec, folder, source, attempt, timeout, checkpoint):
    image = api.upload(source) if source else None
    graph = make_graph(spec, attempt["stage"], attempt["seed"], image,
                       prefix=f"manai/{uuid4().hex}/{attempt['stage']}")
    save(folder / "workflow.json", graph)
    guard = _comfy_video(api, folder) if attempt["stage"] == "video" else nullcontext()
    with guard as evidence:
        submitted = time.monotonic()
        attempt["prompt_id"] = api.submit(graph)
        if evidence is not None:
            _record_video_job(evidence, prompt_id=attempt["prompt_id"])
        checkpoint()
        print(f"  ComfyUI {attempt['prompt_id']}", flush=True)
        try:
            result = api.wait(attempt["prompt_id"], timeout)
        except GenerationError as exc:
            attempt["server_execution_s"] = execution_seconds(exc.status)
            raise
        finally:
            attempt["queue_and_execution_s"] = round(time.monotonic() - submitted, 3)
    attempt["server_execution_s"] = execution_seconds(result["status"])
    return collect(api, result, spec, folder, attempt)


@contextmanager
def run_lock(root: Path):
    """内核文件锁随进程退出自动释放。保留空锁文件以免并发打开不同文件。"""
    if not (root / "report.json").is_file():
        raise ValueError("指定目录缺少 report.json")
    with (root / ".manai.lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("任务正在执行或目录无法加锁，请检查其他终端") from exc
        yield


def execute(root: Path, start: str, api: Comfy, gpu: int, retries: int, timeout: int):
    with run_lock(root):
        return _execute(root, start, api, gpu, retries, timeout)


def _execute(root: Path, start: str, api: Comfy, gpu: int, retries: int, timeout: int):
    spec, report = read(root / "job.json"), read(root / "report.json")
    stages = STAGES[STAGES.index(start):]
    attempts, selected = report["attempts"], report["selected"]

    def checkpoint():
        report["summary"] = summarize(attempts)
        save(root / "report.json", report)

    # 预检不计为生成尝试。失败时已有的成片和选择均保持原样。
    check_encoder()
    spec["models"] = resolve_models(spec, api.get("/object_info"), stages)
    for stage in stages:
        source = source_for(root, spec, stage, selected)
        # 上游改变后，旧下游不能继续作为当前版本；其路径留在历史中。
        for obsolete in STAGES[STAGES.index(stage):]:
            selected.pop(obsolete, None)
        for retry in range(retries + 1):
            number = 1 + sum(a["stage"] == stage for a in attempts)
            reason = "initial" if number == 1 else ("manual" if stage == start else "downstream")
            seed = (spec["seed"] + STAGES.index(stage) + 3 * (number - 1)) % 2**63
            folder = root / f"{stage}-{number:02d}"
            folder.mkdir()
            attempt = dict(stage=stage, number=number, seed=seed, status="running",
                           reason="retry" if retry else reason,
                           started_at=datetime.now(timezone.utc).isoformat(),
                           source=source.relative_to(root.resolve()).as_posix() if source else None,
                           server_execution_s=None, queue_and_execution_s=None)
            attempts.append(attempt)
            checkpoint()
            print(f"{stage} 第 {number} 次，种子 {seed}", flush=True)
            meter = Vram(gpu)
            begin = time.monotonic()
            try:
                with meter:
                    target = generate(api, spec, folder, source, attempt, timeout, checkpoint)
                selected[stage] = target.relative_to(root).as_posix()
                attempt.update(status="success", artifact=selected[stage])
                break
            except Cancelled as exc:
                attempt.update(status="cancelled", error=str(exc))
                raise
            except (Pending, KeyboardInterrupt) as exc:
                attempt.update(status="unknown", error=str(exc) or "手动中断，需检查队列")
                raise
            except Exception as exc:
                attempt.update(status="failed", error=str(exc))
                if not isinstance(exc, GenerationError) or retry >= retries:
                    raise
                print(f"  已明确失败，将重试。{exc}", flush=True)
            finally:
                attempt.update(elapsed_s=round(time.monotonic() - begin, 3), vram=meter.result())
                checkpoint()
                print(f"  {attempt['status']}，耗时 {attempt['elapsed_s']} 秒，"
                      f"整卡峰值 {meter.peak if meter.peak is not None else '未知'} MiB", flush=True)
    return report
