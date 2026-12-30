"""Durable single-GPU workbench queue. Only the consumer touches the embedded executor."""
import asyncio
import os
from pathlib import Path
import queue
import re
from secrets import randbits
import threading
import time
import traceback

from . import embedded_probe as embedded
from .graphs import make_graph, settings, STYLES
from .media import verify_image
from .metrics import TaskMetrics, checksum
from .pipeline import read, save
from .local_voice import VoiceEngine, VoiceUnavailable, normalize_request

KEY = re.compile(r"[0-9a-f]{32}")
SIZES = ((1024, 576), (576, 1024), (768, 768))
ACTIVE = {"queued", "running", "cancelling"}


class Conflict(ValueError):
    pass


def validate(request):
    allowed = {"id", "kind", "character", "prompt", "style", "retryOf"}
    board = request.get("kind") == "board"
    ids = ["id"]
    if "retryOf" in request:
        ids.append("retryOf")
    if board:
        allowed.update(("ratio", "cue", "visual"))
        if "cue" in request:
            cue = request["cue"]
            if not isinstance(cue, dict) or set(cue) != {"presence", "scene", "prop"}:
                raise ValueError("请检查本镜出镜清单")
            if cue["presence"] not in ("actor", "back", "hands", "none"):
                raise ValueError("出镜方式无效")
            for field in ("scene", "prop"):
                if not isinstance(cue[field], str) or len(cue[field]) > 300:
                    raise ValueError("请检查场景或道具描述")
                cue[field].encode("utf-8")
        if "cue" not in request or request["cue"]["presence"] in ("actor", "back"):
            allowed.add("reference")
            ids.append("reference")
        if "visual" in request:
            ids.append("visual")
        if type(request.get("ratio")) is not int or request["ratio"] not in range(len(SIZES)):
            raise ValueError("无效的分镜比例")
    if request.keys() - allowed or request.get("kind") not in ("character", "board"):
        raise ValueError("只接受角色和分镜参数")
    for name in ids:
        if not isinstance(request.get(name), str) or not KEY.fullmatch(request[name]):
            raise ValueError("任务编号无效")
    for name, limit in (("character", 550), ("prompt", 20100), ("style", 8)):
        value = request.get(name)
        if not isinstance(value, str) or not value.strip() or len(value) > limit:
            raise ValueError("请检查角色、画风及画面描述")
        value.encode("utf-8")
    if request["style"] not in STYLES:
        raise ValueError("不支持的画风")


def validate_video(request):
    for name in ("board", "id"):
        if not isinstance(request.get(name), str) or not KEY.fullmatch(request[name]):
            raise ValueError("无效的任务编号")
    if request.get("kind") == "motion":
        if (set(request) != {"id", "kind", "board", "seconds"}
                or type(request["seconds"]) is not int or not 2 <= request["seconds"] <= 10):
            raise ValueError("请指定分镜及有效时长")
        return
    if set(request) - {"profile"} != {"id", "kind", "board", "model", "motion"} or request["kind"] != "video":
        raise ValueError("请指定分镜、模型及动作")
    if request["model"] not in ("h3", "wan"):
        raise ValueError("请选择 H3 或 Wan")
    if "profile" in request and (request["model"] != "wan" or request["profile"] != "draft"):
        raise ValueError("试片仅支持 Wan，请检查生成档位")
    text = request["motion"]
    if not isinstance(text, str) or not text.strip() or len(text) > 1200:
        raise ValueError("请填写 1 至 1200 字的动作描述")
    text.encode("utf-8")


def video_steps(request):
    return 12 if request.get("profile") == "draft" else 20


class ImageQueue:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.measure = self.root.name.startswith(("p22-custom-", "p22-studio-"))
        self.pending = queue.Queue()
        self.jobs = {}
        for path in self.root.glob("*/job.json"):
            key = path.parent.name
            if not KEY.fullmatch(key):
                continue
            job = read(path)
            if job["id"] != key:
                raise ValueError("任务目录与编号不符")
            self.jobs[key] = job
            if job["kind"] in ("video", "motion") and job["status"] == "queued":
                continue
            if job["status"] in ACTIVE:
                self.update(key, status="failed", error="上次本机服务已中断，请重试")
            elif job["status"] == "success" and not self.result(key).is_file():
                self.update(key, status="failed", error="找不到生成的素材，请重试")

        for job in sorted(self.jobs.values(), key=lambda j: (-j.get("priority", 0), j.get("created", 0))):
            if job["status"] == "queued":
                self.pending.put(job["id"])

    def result(self, key):
        if self.jobs[key]["kind"] == "motion":
            return self.root / key / "motion.txt"
        if self.jobs[key]["kind"] == "video":
            return self.root / key / "result.mp4"
        if self.jobs[key]["kind"] == "voice":
            return self.root / key / "result.wav"
        return self.image(key)

    def image(self, key):
        return self.root / key / "result.png"

    def update(self, key, **changes):
        with self.lock:
            job = {**self.jobs[key], **changes}
            save(self.root / key / "job.json", job)
            self.jobs[key] = job
            return self.get(key)

    def get(self, key):
        with self.lock:
            job = self.jobs[key]
            return {k: v for k, v in job.items() if k != "request"}

    def _retry_voice(self, key):
        with self.lock:
            job = self.jobs[key]
            if job["status"] not in ("failed", "cancelled"):
                return
            if self.pending.qsize() >= 128:
                raise Conflict("本机队列已满，请稍后重试")
            self.result(key).unlink(missing_ok=True)
            job = {name: value for name, value in job.items()
                   if name not in ("error", "errorKind", "sha256", "seconds", "pid", "performance")}
            job.update(status="queued", step=0, phase="等待显卡", seed=randbits(48),
                       created=time.time())
            save(self.root / key / "job.json", job)
            self.jobs[key] = job
            self.pending.put(key)

    def submit(self, request, *, video=False, voice=False):
        if video:
            validate_video(request)
            kind = request["kind"]
        elif voice:
            request = normalize_request(request, self.root)
            kind = "voice"
        else:
            validate(request)
            kind = request["kind"]
        key = request["id"]
        with self.lock:
            if key in self.jobs:
                if self.jobs[key]["kind"] != kind or self.jobs[key]["request"] != request:
                    raise Conflict("任务编号已使用")
                if voice and self.jobs[key]["status"] == "success" and not self.result(key).is_file():
                    self.update(key, status="failed", error="找不到生成的素材，请重试")
                if voice and self.jobs[key]["status"] in ("failed", "cancelled"):
                    self._retry_voice(key)
                return self.get(key)
            if video:
                board = self.jobs.get(request["board"])
                if not board or board["kind"] != "board" or board["status"] != "success":
                    raise Conflict("请先生成分镜图")
            if "retryOf" in request:
                previous = self.jobs.get(request["retryOf"])
                if not previous or previous["status"] not in ("failed", "cancelled"):
                    raise Conflict("只有失败或已取消的任务可以重试")
                fields = (request.keys() | previous["request"].keys()) - {"id", "retryOf"}
                if any(previous["request"].get(k) != request.get(k) for k in fields):
                    raise Conflict("参数已变更，请重新生成")
            if "visual" in request:
                visual = self.jobs.get(request["visual"])
                if (not visual or visual["status"] != "success" or visual["kind"] != "board"
                        or visual["request"]["style"] != request["style"]):
                    raise Conflict("请使用已完成的同画风分镜作为参考")
            if "reference" in request:
                ref = self.jobs.get(request["reference"])
                if not ref or ref["status"] != "success" or ref["kind"] != "character":
                    raise Conflict("请先生成角色图")
                if any(request[k] != ref["request"][k] for k in ("character", "style")):
                    raise Conflict("角色或画风已变更，请重新生成角色图")
            if self.pending.qsize() >= 128:
                raise Conflict("本机队列已满，请稍后重试")
            (self.root / key).mkdir()
            job = dict(id=key, kind=kind, request=request, status="queued",
                       seed=randbits(48), step=0, total=video_steps(request) if video else 1 if kind == "voice" else 4,
                       phase="等待显卡", created=time.time())
            save(self.root / key / "job.json", job)
            self.jobs[key] = job
            self.pending.put(key)
            return self.get(key)

    def voice(self, text, choice, cancelled=lambda: False):
        request = normalize_request({"text": text, "voice": choice}, self.root)
        key = request["id"]
        with self.lock:
            existing = self.jobs.get(key)
            if existing and (existing["kind"] != "voice" or existing["request"] != request):
                raise Conflict("任务编号已使用")
            if existing and existing["status"] == "success":
                if self.result(key).is_file():
                    return self.result(key)
                self.update(key, status="failed", error="找不到生成的素材，请重试")
        self.submit(request, voice=True)
        deadline = time.monotonic() + float(os.getenv("MANAI_TTS_TIMEOUT", "900"))
        while time.monotonic() < deadline:
            if cancelled():
                raise ConnectionAbortedError
            with self.lock:
                job = self.jobs[key]
                status = job["status"]
                if status == "success":
                    result = self.result(key)
                    if result.is_file():
                        return result
                    raise ValueError("配音结果已丢失，请重试")
                if status in ("failed", "cancelled"):
                    if job.get("errorKind") == "unavailable":
                        raise VoiceUnavailable(job.get("error") or "本机配音模型不可用")
                    raise ValueError(job.get("error") or "配音生成失败")
            time.sleep(.1)
        raise Conflict("配音生成超时，请稍后重试")

    def available_videos(self, takes):
        if not isinstance(takes, list) or len(takes) > 128:
            raise ValueError("请检查待核对的视频版本")
        verified = {}

        def intact(job):
            key = job["id"]
            if key in verified:
                return verified[key]
            with self.lock:
                current = self.jobs[key]
                expected = current.get("sha256")
                path = self.result(key)
                usable = current["status"] == "success" and path.resolve() == path
            if usable:
                try:
                    actual = checksum(path)
                    if expected is None:
                        with self.lock:
                            current = self.jobs[key]
                            usable = (current["status"] == "success"
                                      and not ("sha256" in current and current["sha256"] != actual))
                            if usable:
                                self.update(key, sha256=actual)
                    else:
                        usable = expected == actual
                except OSError:
                    usable = False
            verified[key] = usable
            return verified[key]

        available = []
        for take in takes:
            if not isinstance(take, dict) or not isinstance(take.get("id"), str) or not KEY.fullmatch(take["id"]):
                raise ValueError("视频编号无效")
            with self.lock:
                clip = self.jobs.get(take["id"])
                if not clip or clip["kind"] != "video":
                    continue
                req = clip["request"]
                board = self.jobs.get(req["board"])
            if (board and board["kind"] == "board" and take.get("seed") == clip["seed"]
                    and all(take.get(k) == req.get(k) for k in ("board", "model", "profile", "motion"))
                    and intact(board) and intact(clip)):
                available.append(clip["id"])
        return available

    def remove_video(self, key):
        with self.lock:
            job = self.jobs[key]
            if job["kind"] != "video" or job["status"] not in ("success", "deleted"):
                raise Conflict("只能删除已完成的片段")
            self.result(key).unlink(missing_ok=True)
            return self.update(key, status="deleted")

    def prioritize(self, key):
        # Queue.get may already have handed a job to the worker before it takes self.lock.
        with self.lock, self.pending.mutex:
            job = self.jobs[key]
            waiting = self.pending.queue
            if job["kind"] != "video" or job["status"] != "queued" or key not in waiting:
                raise Conflict("只能优先处理还在排队的视频")
            result = self.update(key, priority=time.time_ns())
            waiting.remove(key)
            waiting.appendleft(key)
            return result

    def cancel(self, key):
        with self.lock:
            status = self.jobs[key]["status"]
            if status == "queued":
                extra = {}
                if self.measure:
                    extra["performance"] = dict(queue_s=max(0, time.time()-self.jobs[key]["created"]))
                return self.update(key, status="cancelled", **extra)
            if status == "running":
                return self.update(key, status="cancelling", phase="正在取消")
            return self.get(key)

    async def consume(self, renderer):
        while True:
            await asyncio.sleep(0)
            try:
                key = self.pending.get(timeout=.25)
            except queue.Empty:
                continue
            with self.lock:
                skip = self.jobs[key]["status"] != "queued"
                if not skip:
                    self.update(key, status="running", pid=os.getpid(), phase="加载模型")
            if skip:
                if self.pending.empty():
                    renderer.release()
                continue

            meter = TaskMetrics(self.jobs[key]["created"]) if self.measure else None

            def progress(**values):
                if meter and "phase" in values:
                    meter.phase(values["phase"])
                with self.lock:
                    if self.jobs[key]["status"] == "cancelling":
                        return True
                    if values:
                        self.update(key, **values)
                    return False

            started = time.monotonic()
            output = None
            error = None
            error_kind = None
            try:
                output = await renderer.generate(self.jobs[key], progress)
                if output is None and self.get(key)["status"] != "cancelling":
                    raise RuntimeError("本机推理没有返回素材，请重试")
            except VoiceUnavailable as exc:
                if self.get(key)["status"] != "cancelling":
                    error = str(exc)[:320] or "本机配音模型不可用"
                    error_kind = "unavailable"
            except Exception as exc:
                if self.get(key)["status"] != "cancelling":
                    if not isinstance(exc, ValueError):
                        traceback.print_exc()
                    error = str(exc)[:320] or "推理失败，请检查本机环境"
            finally:
                elapsed = round(time.monotonic()-started, 3)
                if meter:
                    self.update(key, performance=await asyncio.to_thread(meter.finish))
            with self.lock:
                if self.jobs[key]["status"] == "cancelling":
                    self.update(key, status="cancelled", seconds=elapsed)
                elif error:
                    extra = {"errorKind": error_kind} if error_kind else {}
                    self.update(key, status="failed", error=error, seconds=elapsed, **extra)
                else:
                    try:
                        output.replace(self.result(key))
                        extra = {"sha256": checksum(self.result(key))}
                        if self.jobs[key]["kind"] == "motion":
                            extra["description"] = self.result(key).read_text("utf-8")
                        self.update(key, status="success", phase="完成", seconds=elapsed, **extra)
                    except OSError as exc:
                        self.update(key, status="failed", error=str(exc)[:320], seconds=elapsed)
            # Each new image graph reloads its encoders. Release the previous
            # graph even when the rest of an episode is already queued.
            if self.jobs[key]["kind"] in ("character", "board") or self.pending.empty():
                renderer.release()


class ImageEvents(embedded.Events):
    phases = {"model":"加载模型", "clip":"加载文本编码器", "text":"编码提示词",
              "load":"读取角色图", "encode":"编码角色图", "sample":"采样",
              "decode":"解码图片", "save":"保存图片"}

    def send_sync(self, event, data, sid=None):
        if event == "executing" and data.get("node") in self.phases:
            if self.progress(phase=self.phases[data["node"]]):
                from comfy import model_management
                model_management.interrupt_current_processing(True)


class EmbeddedImages:
    def __init__(self, home, root):
        self.home = home
        self.root = root
        self.executor = None
        self.events = ImageEvents()
        self.voice = VoiceEngine(root, comfy=home)

    def release_comfy(self):
        if self.executor is not None:
            embedded.free_models(self.executor)

    def release_voice(self):
        self.voice.release()

    def release(self):
        self.release_comfy()
        self.release_voice()

    async def generate(self, job, progress):
        request = job["request"]
        key, kind = job["id"], job["kind"]
        if kind == "voice":
            self.release_comfy()
            if progress(phase="准备配音"):
                return None
            return await asyncio.to_thread(self.voice.render, job, self.root / key, progress)
        if kind in ("motion", "video"):
            from .local_video import render
            self.release()
            return await render(self.home, self.root / key, job, progress)
        self.release_voice()
        directory = self.root / key
        reference = request["reference"] + "/result.png" if "reference" in request else None
        if reference and not (self.root / reference).is_file():
            raise ValueError("找不到角色参考图，请恢复原图后重试或重新生成角色图")
        width, height = (640, 640) if kind == "character" else SIZES[request["ratio"]]
        spec = settings(request["prompt"], request["style"], job["seed"], width=width,
                        height=height, character=request["character"])
        if kind == "character":
            spec["portrait"] = True
        if "cue" in request:
            spec["cue"] = request["cue"]
        if "visual" in request:
            spec["visual"] = request["visual"] + "/result.png"
            if not (self.root / spec["visual"]).is_file():
                raise ValueError("找不到本镜场景或道具参考图，请恢复后重试")
        self.events.progress = progress
        if self.executor is None:
            self.executor = await embedded.init(self.home, self.root, spec, images_only=True, events=self.events)
        import folder_paths
        import torch
        if progress(gpu=torch.cuda.get_device_name(0), phase="准备推理"):
            return None
        folder_paths.set_output_directory(str(directory))
        # SaveImage captures the output folder in its constructor. Do not reuse it across tasks.
        self.executor.reset()
        graph = make_graph(spec, kind, job["seed"], reference, prefix=kind)
        report = {"pid": os.getpid(), "stages": {kind: {}}}
        try:
            paths = await embedded.run_graph(self.executor, directory, kind, graph, report,
                on_sample=lambda value, total: progress(step=value, total=total, phase="采样"))
        finally:
            save(directory / "report.json", report)
        verify_image(paths[0], width, height)
        return paths[0]
