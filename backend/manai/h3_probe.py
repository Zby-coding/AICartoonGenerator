"""Local MiniMax H3 FL2VA test. Run only in its own manai interpreter."""
import argparse
import asyncio
import gc
import os
from pathlib import Path
import shutil
import sys
import time
from uuid import uuid4

from .batch_lock import video_worker
from .embedded_probe import BASE, board_input, configure_comfy, gpu, offline
from .graphs import FRAMES, prompts
from .metrics import StageClock
from .media import check_encoder, encode, encode_frames
from .pipeline import save


FILES = {
    "diffusion_models": "minimax_h3_fl2va_pruned_int8_convrot_official.safetensors",
    "text_encoders": "qwen3vl_32b_minimax_h3_int8_convrot.safetensors",
    "vae": "minimax_h3_video_vae_fp16_official.safetensors",
}
WIDTH, HEIGHT, LENGTH = 1344, 768, 124
PROMPT = (
    "以 <Picture 1> 为首帧。清晨窗边的二维日系手绘动画，干净锐利的轮廓，稳定的赛璐璐色块。"
    "云笙，黑色低马尾，青色长风衣。窗前只有一只浅粉色折纸鹤，折痕清晰，始终完整留在画面右侧。"
    "0至2秒，云笙微微转头，目光落向纸鹤，额前的几缕黑发被风轻轻吹动。"
    "2至5秒，纸鹤缓缓扇动两次纸翼，轻轻悬浮，云笙眨一次眼睛。"
    "单一连续镜头，极缓慢地推近，五官和窗框线条清晰稳定，晨光柔和，画面无文字。全程无声。"
)


def video_prompt(spec):
    return "以 <Picture 1> 为首帧。" + prompts(spec)["video"]


def model_files():
    import folder_paths
    from safetensors import safe_open

    found = {}
    for category, name in FILES.items():
        matches = [n for n in folder_paths.get_filename_list(category) if Path(n).name == name]
        if len(matches) != 1:
            raise FileNotFoundError(f"Expected one {category}/{name}, found {matches}")
        path = Path(folder_paths.get_full_path_or_raise(category, matches[0]))
        with safe_open(path, framework="numpy") as weights:
            if not weights.keys():
                raise ValueError(f"No tensors in {path}")
            found[category] = dict(name=matches[0], bytes=path.stat().st_size, tensors=len(weights.keys()))
    return found


def release():
    from comfy import model_management as mm
    mm.unload_all_models()
    gc.collect()
    mm.soft_empty_cache(force=True)


def condition(files, prompt, width=WIDTH, height=HEIGHT, *, clock=None):
    import nodes
    from comfy_extras.nodes_minimax_h3 import MiniMaxH3ImageToVideo
    image = nodes.LoadImage().load_image("board.png")[0]
    if clock:
        clock.mark("loading_s")
    clip = nodes.CLIPLoader().load_clip(files["text_encoders"]["name"], "minimax")[0]
    vae = nodes.VAELoader().load_vae(files["vae"]["name"])[0]
    if clock:
        clock.mark("conditioning_s")
    return MiniMaxH3ImageToVideo.execute(clip, vae, prompt, width, height, LENGTH,
                                         first_frame=image).result


def sample(files, positive, latent, seed, steps, *, sampler=None, clock=None):
    import nodes
    import torch
    from comfy.nested_tensor import NestedTensor
    from comfy_extras import nodes_custom_sampler as sampling

    if clock:
        clock.mark("loading_s")
    model = nodes.UNETLoader().load_unet(files["diffusion_models"]["name"], "default")[0]
    if clock:
        clock.mark("sampling_s")
    # H3 has two packed streams. Freeze the unused audio stream at zero.
    video, audio = latent["samples"].unbind()
    latent["noise_mask"] = NestedTensor([torch.ones_like(video), torch.zeros_like(audio)])
    noise = sampling.RandomNoise.execute(seed)[0]
    guider = sampling.BasicGuider.execute(model, positive)[0]
    if sampler is None:
        sampler = sampling.KSamplerSelect.execute("res_multistep")[0]
    sigmas = sampling.BasicScheduler.execute(model, "simple", steps, 1.0)[0]
    result = sampling.SamplerCustomAdvanced.execute(noise, guider, sampler, sigmas, latent)[0]
    return result["samples"].unbind()[0].cpu().contiguous()


def decode(files, video, root, width=WIDTH, height=HEIGHT, *, studio=False):
    import nodes
    vae = nodes.VAELoader().load_vae(files["vae"]["name"])[0]
    images = nodes.VAEDecode().decode(vae, {"samples": video})[0]
    if tuple(images.shape) != (LENGTH, height, width, 3):
        raise ValueError(f"Unexpected H3 output {tuple(images.shape)}")
    if studio:
        return images[:FRAMES].cpu().numpy()
    frames = root / "frames"
    frames.mkdir()
    paths = nodes.SaveImage().save_images(images[:FRAMES], "frames/h3")["ui"]["images"]
    for i, entry in enumerate(paths):
        (frames / entry["filename"]).rename(frames / f"{i:03d}.png")


async def run(opts, root, report, *, motion=None, seed=None, canvas=None):
    sys.addaudithook(offline)
    args = configure_comfy(opts.comfy.resolve(), root)
    args.reserve_vram = 4.8
    args.disable_pinned_memory = True
    import execution  # initializes the built-in node registry before extensions
    import nodes
    import torch
    import comfy.utils
    import comfyui_version
    from comfy_extras import nodes_custom_sampler, nodes_minimax_h3
    from safetensors.torch import save_file

    clock = StageClock(report.setdefault("timings", {}))

    def mark(phase, **values):
        if phase in ("decoding", "encoding", "complete"):
            clock.mark({"decoding":"decoding_s", "encoding":"packing_s", "complete":None}[phase])
        report.update(phase=phase, **values)
        save(root / "report.json", report)
        print(time.strftime("%H:%M:%S"), phase, values, flush=True)

    check_encoder()
    width, height = canvas or (WIDTH, HEIGHT)
    image, old = board_input(opts.source, studio=True) if canvas else board_input(opts.source)
    shutil.copyfile(image, root / "board.png")
    if motion is not None:
        old["motion"] = motion
    prompt = PROMPT if image.name == "board.png" else video_prompt(old)
    files = model_files()
    if seed is None:
        seed = (old["seed"] + 2) % 2**63
    report.update(models=files, gpu=torch.cuda.get_device_name(0), comfyui=comfyui_version.__version__,
                  source_run=opts.source.name, prompt=prompt, width=width, height=height,
                  length=LENGTH, steps=opts.steps, seed=seed, sampler="res_multistep", scheduler="simple")
    if ("minimax" not in nodes.CLIPLoader.INPUT_TYPES()["required"]["type"][0] or
            nodes_minimax_h3.temporal_shape(LENGTH)[:2] != (LENGTH, 37)):
        raise RuntimeError("Incompatible H3 nodes")
    nodes_custom_sampler.KSamplerSelect.execute(report["sampler"])
    mark("preflight", memory=gpu())
    if opts.check:
        return

    def progress(value, total, preview, prompt_id=None, node_id=None):
        if report["phase"] == "sampling" and total == opts.steps:
            mark("sampling", step=value)

    with torch.inference_mode():
        mark("conditioning")
        positive, latent = condition(files, prompt, width, height, clock=clock)
        release()
        mark("sampling", step=0, after_conditioning=gpu())
        comfy.utils.set_progress_bar_global_hook(progress)
        try:
            video = sample(files, positive, latent, seed, opts.steps, clock=clock)
        finally:
            comfy.utils.set_progress_bar_global_hook(None)
        del positive, latent
        release()
        if not canvas:
            save_file({"video": video}, str(root / "video.safetensors"))
        mark("decoding", after_sampling=gpu())
        frames = decode(files, video, root, width, height, studio=bool(canvas))
        release()
        mark("encoding", after_decoding=gpu())
        if canvas:
            media = encode_frames(frames, root / "shot.mp4", width, height)
        else:
            media = encode(root / "frames", root / "shot.mp4", width, height)
        mark("complete", media=media)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--comfy", type=Path, default=os.environ.get("MANAI_COMFYUI"))
    parser.add_argument("--source", type=Path, default=Path.cwd(), help="已完成的分镜任务目录，默认使用当前目录")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--steps", type=int, choices=range(1, 51), default=20)
    opts = parser.parse_args(argv)
    if not opts.comfy or not (opts.comfy / "execution.py").is_file():
        parser.error("Supply --comfy or MANAI_COMFYUI")
    root = BASE / "runs" / (time.strftime("h3-%Y%m%d-%H%M%S-") + uuid4().hex[:6])
    for subdir in ("user", "temp", "cuda"):
        (root / subdir).mkdir(parents=True)
    print("Run:", root, flush=True)
    os.environ.update(HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1", DO_NOT_TRACK="1",
                      TRANSFORMERS_OFFLINE="1", OTEL_SDK_DISABLED="true", CUDA_CACHE_PATH=str(root / "cuda"))
    start = time.monotonic()
    report = dict(pid=os.getpid(), status="running", phase="initializing")
    save(root / "report.json", report)
    try:
        with video_worker(BASE):
            asyncio.run(run(opts, root, report))
        report["status"] = "checked" if opts.check else "success"
    except BaseException as error:
        report.update(status="failed", error=f"{type(error).__name__}: {error}")
        raise
    finally:
        report["seconds"] = round(time.monotonic() - start, 2)
        save(root / "report.json", report)


if __name__ == "__main__":
    main()
