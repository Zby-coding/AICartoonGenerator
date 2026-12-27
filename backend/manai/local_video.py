"""Isolated local video and motion workers, dispatched by the existing serial GPU queue."""
import argparse
import asyncio
from contextlib import closing, nullcontext
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from . import embedded_probe as wan
from .batch_lock import video_worker
from .pipeline import read, save

PHASES = {"conditioning": "编码首帧和动作", "sampling": "采样", "decoding": "解码视频",
          "encoding": "封装视频", "complete": "检查成片", "draft": "设计动作"}


def draft(home, source, seconds):
    # The ComfyUI distribution carries its CUDA DLLs alongside PyTorch.
    import torch
    if os.name == "nt":
        torch_lib = os.add_dll_directory(str(Path(torch.__file__).parent / "lib"))
    from llama_cpp import Llama, LlamaGrammar
    path = os.getenv("MANAI_MOTION_MODEL")
    model = Path(path) if path else next((home/"models"/"LLM").glob("Qwen3-VL-8B*Q6_K.gguf"), None)
    if not model or not model.is_file():
        raise ValueError("找不到本机 Qwen GGUF，请设置 MANAI_MOTION_MODEL 或手写动作")
    _, spec = wan.board_input(source, studio=True)
    span = min(5, seconds)
    times = (0, round(span*.25, 1), round(span*.8, 1), 5)
    labels = [f"{start:g}–{end:g}秒 " for start,end in zip(times,times[1:])]
    rules = [json.dumps(("" if i == 0 else "\n")+label,ensure_ascii=False)+" action"
             for i,label in enumerate(labels)]
    grammar = LlamaGrammar.from_string("root ::= "+" ".join(rules)
                                      + '\naction ::= [^\\r\\n0-9]{4,36}\n',verbose=False)
    system = ("你是分镜动作导演。针对给定的静态首帧，用中文写一条图生视频的动作指令。"
              "按开始、主动作、收尾各写一行，每行不超过25字。保持原景别、出镜方式和道具数量。无人镜头只能描述环境和运镜。"
              "不要编造人物和物体，不要台词或字幕。仅输出一段90字内的纯文本，不要解释。")
    user = f"原片5秒，主动作在前{span}秒内完成，之后保持收尾姿态。首帧与运镜：{spec['story'][:480]}"
    prompt = (f"<|im_start|>system\n{system}<|im_end|>\n<|im_start|>user\n{user}<|im_end|>\n"
              "<|im_start|>assistant\n")
    with closing(Llama(model_path=str(model), n_ctx=2048, n_threads=min(6, os.cpu_count() or 1),
               n_gpu_layers=0, verbose=False)) as llm:
        result = llm(prompt, temperature=.3, grammar=grammar, max_tokens=320, stop=["<|im_end|>", "<|im_start|>"])
    text = result["choices"][0]["text"].strip()
    if not all(label in text for label in labels) or len(text) > 1200:
        raise ValueError("未生成可用的动作，请重试或手写动作")
    return text


def canvas(source, model):
    ratio = read(source / "job.json")["request"]["ratio"]
    sizes = {"draft": ((640,352),(352,640),(480,480)),
             "wan": ((1280,704),(704,1280),(928,928)),
             "h3": ((1344,768),(768,1344),(768,768))}
    return sizes[model][ratio]


async def run(home, job_dir, folder, check):
    from .local_images import validate_video, video_steps
    job = read(job_dir / "job.json")
    req = job["request"]
    validate_video(req)
    source = job_dir.parent / req["board"]
    if req["kind"] == "motion":
        sys.addaudithook(wan.offline)
        save(folder / "report.json", {"phase":"draft"})
        (folder / "draft.txt").write_text(draft(home, source, req["seconds"]), encoding="utf-8")
        return
    steps = video_steps(req)
    report = {"stages": {}, "phase": "initializing", "model": req["model"], "steps": steps}
    size = canvas(source, req.get("profile", req["model"]))
    if req["model"] == "h3":
        from . import h3_probe
        opts = SimpleNamespace(comfy=home, source=source, steps=steps, check=check)
        await h3_probe.run(opts, folder, report, motion=req["motion"], seed=job["seed"], canvas=size)
    else:
        spec = wan.quality_settings(source, *size, steps, copy_to=folder/"board.png", studio=True)
        spec.update(source_run=source.name, motion=req["motion"], seed=(job["seed"]-2) % 2**63)
        report["settings"] = spec
        await wan.probe(home, folder, report, spec, check=check, studio=True)
    report["status"] = "checked" if check else "success"
    save(folder / "report.json", report)


def stage(report):
    record = report.get("stages", {}).get("video", {})
    sampling = record.get("sampling", {})
    step = sampling.get("step", report.get("step", 0))
    phase = PHASES.get(report.get("phase"), "采样" if step else "加载模型")
    if step == sampling.get("total", report.get("steps", 20)) and phase == "采样":
        phase = "解码视频"
    return {"phase":phase, "step":step}


async def render(home, folder, job, progress):
    # H3, Wan and Qwen have different memory lifetimes and ComfyUI node sets.
    # Exiting the child also releases model memory on failure or cancellation.
    folder = folder.resolve()
    with TemporaryDirectory(dir=folder) as scratch:
        work = Path(scratch)
        try:
            output = await launch(home, folder, work, job, progress)
            if output is not None:
                target = folder / output.name
                output.replace(target)
                return target
        finally:
            report = work / "report.json"
            if report.is_file():
                report.replace(folder / report.name)


async def launch(home, folder, work, job, progress):
    args = [sys.executable, "-B", "-s", "-X", "utf8", "-u", "-m", "manai.local_video",
            "--comfy", str(home), "--job", str(folder), "--work", work.name]
    log = folder / "worker.log"
    with log.open("wb") as stream:
        proc = await asyncio.create_subprocess_exec(*args, cwd=wan.BASE, stdout=stream,
                                                   stderr=asyncio.subprocess.STDOUT)
        last = {}
        try:
            while proc.returncode is None:
                try:
                    state = stage(read(work / "report.json"))
                except (OSError, ValueError):
                    state = last
                if progress(**(state if state != last else {})):
                    return None
                last = state
                try:
                    await asyncio.wait_for(proc.wait(), timeout=.5)
                except asyncio.TimeoutError:
                    pass
        finally:
            if proc.returncode is None and os.name == "nt":
                # FFmpeg can still hold the temporary MP4 open after its parent exits.
                try:
                    await asyncio.to_thread(subprocess.run, ["taskkill.exe", "/PID", str(proc.pid), "/T", "/F"],
                                            capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=5)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            if proc.returncode is None:
                proc.kill()
            await proc.wait()
    if proc.returncode:
        with log.open("rb") as stream:
            stream.seek(max(0, log.stat().st_size-2048))
            lines = stream.read().decode("utf-8","replace").strip().splitlines()
        raise ValueError((lines[-1] if lines else f"本机推理退出 {proc.returncode}")[:300])
    return work / ("draft.txt" if job["kind"] == "motion" else "shot.mp4")


def main(argv=None):
    args = argparse.ArgumentParser()
    args.add_argument("--job", type=Path, required=True)
    args.add_argument("--comfy", type=Path, required=True)
    args.add_argument("--work")
    args.add_argument("--check", action="store_true")
    opts = args.parse_args(argv)
    job_dir = opts.job.resolve()
    folder = (job_dir / opts.work).resolve() if opts.work else job_dir
    if folder != job_dir and folder.parent != job_dir:
        args.error("Invalid scratch folder")
    for subdir in ("user", "temp"):
        (folder/subdir).mkdir(exist_ok=True)
    # Compiled CUDA kernels can outlive a shot. Keep media and model state isolated.
    cache = job_dir.parent / "cuda"
    cache.mkdir(exist_ok=True)
    os.environ.update(CUDA_CACHE_PATH=str(cache), HF_HUB_OFFLINE="1",
                      HF_HUB_DISABLE_TELEMETRY="1", TRANSFORMERS_OFFLINE="1", DO_NOT_TRACK="1")
    # Different studio services have independent queues. Wait inside the
    # cancellable child, before importing either video model.
    video = read(job_dir/"job.json")["kind"] == "video"
    with video_worker(wan.BASE) if video else nullcontext():
        asyncio.run(run(opts.comfy.resolve(), job_dir, folder, opts.check))


if __name__ == "__main__":
    main()
