"""One-shot local probe for ComfyUI 0.34.0. No HTTP server or external nodes."""
import argparse
import asyncio
import gc
import os
from pathlib import Path
import shutil
import socket
import sys
import time
from uuid import uuid4

from .batch_lock import video_worker
from .graphs import FRAMES, STAGES, make_graph, settings
from .metrics import StageClock
from .media import check_encoder, encode, encode_frames, verify_image
from .pipeline import read, save


BASE = Path(__file__).resolve().parents[1]
EXTRAS = ("custom_sampler", "flux", "edit_model", "wan", "images", "model_advanced")


def board_story(req):
    cue = req.get("cue", {})
    presence = cue.get("presence", "actor")
    cast = {"none": "无人空镜", "hands": "仅双手与袖口入画",
            "back": "仅见人物背影，" + req["character"], "actor": req["character"]}[presence]
    details = (req["prompt"], cast, cue.get("scene"), cue.get("prop"))
    story = "。".join(part.rstrip("。") for part in details if part)
    return story, cast


def board_input(source, *, studio=False):
    """Read a completed workbench job or an original probe. Never execute a saved graph."""
    if (source / "job.json").is_file():
        from .local_images import SIZES, validate
        job = read(source / "job.json")
        req = job["request"]
        validate(req)
        if (job.get("id") != source.name or req["id"] != source.name or
                job.get("kind") != "board" or req["kind"] != "board" or job.get("status") != "success"):
            raise ValueError("请选择已成功生成的分镜任务")
        if not studio and req["ratio"] != 0:
            raise ValueError("当前动态验收只支持横版分镜")
        width, height = SIZES[req["ratio"]]
        path = source / "result.png"
        verify_image(path, width, height)
        cue = req.get("cue", {})
        presence = cue.get("presence", "actor")
        story, cast = board_story(req)
        motion = "沿用首帧构图，动作轻微自然，场景和物体形状稳定，画面无文字"
        if presence == "actor" and "一只" in cue.get("prop", "") and "纸鹤" in cue["prop"]:
            motion = ("0至2秒，人物注视纸鹤，额前发丝微动。2至5秒，人物自然眨眼一次，"
                      "一只折纸鹤轻轻上下浮动，保持折痕、颜色和轮廓，始终留在画面中。" + motion)
        return path, settings(story, req["style"], job["seed"], character=cast, motion=motion,
                              width=width, height=height)
    previous = read(source / "report.json")
    if previous["stages"].get("board", {}).get("status") != "success":
        raise ValueError("对照任务没有已完成的分镜")
    old = previous["settings"]
    verify_image(source / "board.png", old["width"], old["height"])
    return source / "board.png", old


def quality_settings(source, width, height, steps, *, copy_to=None, studio=False):
    path, old = board_input(source, studio=studio)
    if copy_to is not None:
        shutil.copyfile(path, copy_to)
    return settings(old["story"], old["style"], old["seed"], character=old["character"],
                    motion=old["motion"], width=width, height=height, steps=steps)


def quality_graph(spec, image):
    graph = make_graph(spec, "video", spec["seed"] + 2, image, prefix="raw/shot")
    # Local ComfyUI TI2V-5B template. Keep the whole 31-step latent time axis
    # in each spatial tile so the causal decoder keeps its temporal history.
    graph["shift"]["inputs"]["shift"] = 8.0
    graph["decode"]["inputs"].update(tile_size=448, overlap=96, temporal_size=128)
    graph["negative"]["inputs"]["text"] += (
        "，五官错位，脸部模糊，轮廓融化，色彩溢出，彩色条纹，重影，背景扭曲，物体凭空消失"
    )
    return graph


def offline(event, args):
    # This probe owns its interpreter. Never contact a server, even on loopback.
    if event in {"socket.connect", "socket.bind", "socket.sendto", "socket.sendmsg"}:
        if args[0].family in (socket.AF_INET, socket.AF_INET6):
            raise PermissionError(f"Network disabled in local probe ({event})")


class Events:
    """Only the local callbacks needed by the executor. No server, queue or sockets."""
    clock = None
    on_node = None
    phases = {"model":"loading_s", "clip":"loading_s", "vae":"loading_s",
              "load":"conditioning_s", "text":"conditioning_s", "negative":"conditioning_s",
              "latent":"conditioning_s", "sample":"sampling_s", "decode":"decoding_s"}

    client_id = None
    last_node_id = None
    sockets_metadata = {}

    def send_sync(self, event, data, sid=None):
        if event == "executing":
            if self.clock:
                self.clock.mark(self.phases.get(data["node"]))
            if self.on_node:
                self.on_node(data["node"])
            print(time.strftime("%H:%M:%S"), "node", data["node"], flush=True)


def free_models(executor):
    from comfy import model_management as mm
    executor.reset()
    mm.unload_all_models()
    gc.collect()
    mm.soft_empty_cache(force=True)
    return gpu()


def gpu():
    import torch
    torch.cuda.synchronize()
    return {key: round(fn() / 2**20, 1) for key, fn in (
        ("allocated_mib", torch.cuda.memory_allocated),
        ("reserved_mib", torch.cuda.memory_reserved),
        ("peak_allocated_mib", torch.cuda.max_memory_allocated),
        ("peak_reserved_mib", torch.cuda.max_memory_reserved),
    )}


def configure_comfy(home, root):
    sys.path.insert(0, str(home))
    from comfy.cli_args import args
    args.disable_all_custom_nodes = args.disable_api_nodes = True
    args.disable_dynamic_vram = args.disable_metadata = True
    import folder_paths
    folder_paths.set_output_directory(str(root))
    folder_paths.set_input_directory(str(root))
    folder_paths.set_user_directory(str(root / "user"))
    folder_paths.set_temp_directory(str(root / "temp"))
    for category in ("diffusion_models", "text_encoders", "vae"):
        folder_paths.add_model_folder_path(category, str(Path(os.getenv("MANAI_MODELS", BASE / "models")) / category), is_default=True)
    return args


async def init(home, root, spec, *, images_only=False, events=None):
    configure_comfy(home, root)
    import folder_paths
    video_only = "source_run" in spec
    for key, name in spec["models"].items():
        if images_only and key.startswith("video"):
            continue
        if video_only and not key.startswith("video"):
            continue
        category = ("text_encoders" if key.endswith("_clip") else
                    "vae" if key.endswith("_vae") else "diffusion_models")
        if not folder_paths.get_full_path(category, name):
            raise FileNotFoundError(name)

    import execution
    import nodes
    await nodes.init_public_apis()
    # Avoid importing unrelated plug-ins, third-party startup hooks and API nodes.
    modules = ("wan", "images", "model_advanced") if video_only else EXTRAS
    if images_only:
        modules = ("custom_sampler", "flux", "edit_model", "images")
    for module in modules:
        path = home / "comfy_extras" / f"nodes_{module}.py"
        if not await nodes.load_custom_node(str(path), module_parent="comfy_extras"):
            raise RuntimeError(f"Cannot load built-in {path.name}")
    stages = ("character", "board") if images_only else (("video",) if video_only else STAGES)
    required = {item["class_type"] for stage in stages
                for item in make_graph(spec, stage, 42, "probe.png").values()}
    missing = required - nodes.NODE_CLASS_MAPPINGS.keys()
    if missing:
        raise RuntimeError(f"Missing built-ins: {sorted(missing)}")
    return execution.PromptExecutor(events or Events(), cache_type=execution.CacheType.CLASSIC,
                                    cache_args={"lru": 0, "ram": 0, "ram_inactive": 0})


async def run_graph(executor, root, stage, graph, report, *, on_sample=None, check=False, direct_video=False):
    import torch
    import execution
    import comfy.utils
    from comfy import model_management as mm
    uid = uuid4().hex
    record = report["stages"][stage]
    save(root / (stage + ".json"), graph)
    valid, error, outputs, node_errors = await execution.validate_prompt(uid, graph, None)
    if not valid or node_errors or "save" not in outputs:
        raise ValueError(f"Invalid {stage}: {error} {node_errors}")
    if check:
        record.update(status="checked", pid=os.getpid(), prompt_id=uid)
        return []
    torch.cuda.reset_peak_memory_stats()
    record.update(pid=os.getpid(), prompt_id=uid, before=gpu())
    save(root / "report.json", report)

    def progress(value, total, preview, prompt_id=None, node_id=None):
        print(time.strftime("%H:%M:%S"), stage, value, "/", total, flush=True)
        if node_id in (None, "sample") and total == graph.get("sample", {}).get("inputs", {}).get("steps", 4):
            record["sampling"] = {"step": value, "total": total}
            save(root / "report.json", report)
            if on_sample and on_sample(value, total):
                mm.interrupt_current_processing(True)
        if stage == "cancel" and value >= 1 and total == 4:
            record["cancel_requested_at_step"] = value
            mm.interrupt_current_processing(True)
        mm.throw_exception_if_processing_interrupted()

    comfy.utils.set_progress_bar_global_hook(progress)
    try:
        # The studio only keeps the MP4. Stop before ImageFromBatch clones the entire video.
        await executor.execute_async(graph, uid, {"client_id": "manai"}, ["decode"] if direct_video else outputs)
    finally:
        comfy.utils.set_progress_bar_global_hook(None)
        mm.interrupt_current_processing(False)
        record["after"] = gpu()
    events = [kind for kind, _ in executor.status_messages]
    record["events"] = events
    images = executor.history_result.get("outputs", {}).get("save", {}).get("images", [])
    if stage == "cancel":
        if ("cancel_requested_at_step" not in record or "execution_interrupted" not in events
                or executor.success or images):
            raise RuntimeError("Cancellation was not confirmed")
        return []
    if not executor.success or "execution_success" not in events:
        details = [d.get("exception_message") for k, d in executor.status_messages
                   if k == "execution_error"]
        raise RuntimeError(f"{stage} failed: {details}")
    if direct_video:
        decoded = await executor.caches.outputs.get("decode")
        if decoded is None or not decoded.outputs:
            raise RuntimeError("没有取得 Wan 解码帧")
        frames = decoded.outputs[0][0]
        if len(frames) != FRAMES + 1:
            raise ValueError(f"Wan 解码帧数异常：{len(frames)}")
        return frames[:FRAMES]
    expected = FRAMES if stage == "video" else 1
    if len(images) != expected:
        raise RuntimeError(f"Expected {expected} images, received {len(images)}")
    paths = [(root / image["subfolder"] / image["filename"]).resolve() for image in images]
    if any(not path.is_relative_to(root) or not path.is_file() for path in paths):
        raise ValueError("Unexpected image output path")
    return paths


async def probe(home, root, report, spec, *, check=False, studio=False):
    # asyncio on Windows creates its own loopback wakeup socket pair first.
    sys.addaudithook(offline)
    check_encoder()
    events = Events()
    if "source_run" in spec:
        events.clock = StageClock(report.setdefault("timings", {}))
    if studio:
        def mark(node):
            phase = {"latent": "conditioning", "sample": "sampling", "decode": "decoding",
                     "pack": "encoding", "done": "complete"}.get(node)
            if phase:
                report["phase"] = phase
                save(root / "report.json", report)
        events.on_node = mark
    executor = await init(home, root, spec, events=events)
    import torch
    import comfyui_version
    report.update(status="running", comfyui=comfyui_version.__version__, torch=str(torch.__version__),
                  gpu=torch.cuda.get_device_name(0), initial=gpu())
    video_only = "source_run" in spec
    image = "board.png" if video_only else None
    stages = (("video", 2),) if video_only else (
        ("character", 0), ("cancel", 3), ("board", 1), ("video", 2))
    try:
        for stage, offset in stages:
            started = time.monotonic()
            print(time.strftime("%H:%M:%S"), "START", stage, flush=True)
            record = report["stages"][stage] = {"status": "running"}
            save(root / "report.json", report)
            kind = "character" if stage == "cancel" else stage
            if video_only:
                graph = quality_graph(spec, image)
                params = graph["sample"]["inputs"]
                report["sampling_parameters"] = {name: params[name] for name in
                                                  ("sampler_name", "scheduler", "steps", "cfg", "denoise")}
            else:
                graph = make_graph(spec, kind, spec["seed"] + offset, image,
                                   prefix="raw/shot" if stage == "video" else stage)
            files = await run_graph(executor, root, stage, graph, report, check=check,
                                    direct_video=studio and stage == "video")
            if check:
                return
            if stage == "video":
                if events.clock:
                    events.clock.mark("packing_s")
                if studio:
                    mark("pack")
                    record["media"] = encode_frames(files.cpu().numpy(), root / "shot.mp4",
                                                    spec["width"], spec["height"])
                    mark("done")
                else:
                    frames = root / "frames"
                    frames.mkdir()
                    for i, file in enumerate(files):
                        file.rename(frames / f"{i:03d}.png")
                    record["media"] = encode(frames, root / "shot.mp4", spec["width"], spec["height"])
                if events.clock:
                    events.clock.mark(None)
                record["file"] = "shot.mp4"
            elif stage != "cancel":
                image = stage + ".png"
                files[0].rename(root / image)
                size = (640, 640) if stage == "character" else (spec["width"], spec["height"])
                verify_image(root / image, *size)
                record["file"] = image
            if stage == "board":
                record["released"] = free_models(executor)
            record.update(status="cancelled" if stage == "cancel" else "success",
                          seconds=round(time.monotonic() - started, 2))
            save(root / "report.json", report)
            print(stage, record, flush=True)
    finally:
        report["released"] = free_models(executor)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--comfy", type=Path, default=os.environ.get("MANAI_COMFYUI"))
    parser.add_argument("--quality-from", type=Path, help="Reuse a completed workbench board or probe")
    parser.add_argument("--check", action="store_true", help="Validate video workflow without sampling")
    parser.add_argument("--width", type=int)
    parser.add_argument("--height", type=int)
    parser.add_argument("--steps", type=int, default=20)
    opts = parser.parse_args(argv)
    if opts.check and not opts.quality_from:
        parser.error("--check requires --quality-from")
    if not opts.comfy or not (opts.comfy / "execution.py").is_file():
        parser.error("Supply --comfy PATH or MANAI_COMFYUI")
    root = BASE / "runs" / (time.strftime("embedded-%Y%m%d-%H%M%S-") + uuid4().hex[:6])
    for subdir in ("user", "temp", "cuda"):
        (root / subdir).mkdir(parents=True)
    print("Run:", root, flush=True)
    os.environ.update(HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1", DO_NOT_TRACK="1",
                      TRANSFORMERS_OFFLINE="1", OTEL_SDK_DISABLED="true",
                      CUDA_CACHE_PATH=str(root / "cuda"))
    width = opts.width if opts.width is not None else (1280 if opts.quality_from else 448)
    height = opts.height if opts.height is not None else (704 if opts.quality_from else 256)
    report = {"pid": os.getpid(), "status": "initializing", "stages": {}}
    try:
        if opts.quality_from:
            spec = quality_settings(opts.quality_from, width, height, opts.steps, copy_to=root/"board.png")
            spec["source_run"] = opts.quality_from.name
        else:
            spec = settings("晨光洒进窗前，云笙望向悬停的纸鹤。", "anime", 42,
                            character="云笙，25岁女性，黑色低马尾，青色长风衣",
                            motion="云笙缓慢转头望向右侧的一只白色纸鹤，纸鹤轻轻扇动纸翼，发丝随风微动，镜头轻缓推近。",
                            width=width, height=height, steps=opts.steps)
        report["settings"] = spec
        save(root / "report.json", report)
        with video_worker(BASE):
            asyncio.run(probe(opts.comfy.resolve(), root, report, spec, check=opts.check))
        report["status"] = "checked" if opts.check else "success"
    except BaseException as exc:
        report.update(status="failed", error=str(exc))
        for stage in report["stages"].values():
            if stage["status"] == "running":
                stage["status"] = "failed"
        raise
    finally:
        save(root / "report.json", report)


if __name__ == "__main__":
    main()
