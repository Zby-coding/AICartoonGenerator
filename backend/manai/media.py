"""验证图片、编码 5 秒静音 MP4，并从成片回读帧数。"""
import os
import re
import shutil
import struct
import subprocess
from functools import lru_cache
from pathlib import Path

from .graphs import FPS, FRAMES


def ffmpeg() -> str:
    binary = os.environ.get("MANAI_FFMPEG") or shutil.which("ffmpeg")
    if binary:
        return binary
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError) as exc:
        raise RuntimeError("缺少 FFmpeg，请安装或执行 python -m pip install imageio-ffmpeg") from exc


def convert(*args, cwd=None, stdin=None) -> bytes:
    result = subprocess.run([ffmpeg(), "-nostdin", "-v", "error", "-xerror", *args],
                            input=stdin, capture_output=True, timeout=300, cwd=cwd)
    if result.returncode:
        raise RuntimeError("FFmpeg " + result.stderr.decode("utf-8", "replace")[-1200:])
    return result.stdout


@lru_cache(maxsize=1)
def sync_args() -> tuple[str, ...]:
    """Use -fps_mode on FFmpeg 5.1+ because 8.0 removed the legacy -vsync flag."""
    try:
        head = subprocess.run([ffmpeg(), "-version"], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=10).stdout
        match = re.search(r"version n?(\d+)\.(\d+)", head)
        if match and (int(match.group(1)), int(match.group(2))) >= (5, 1):
            return ("-fps_mode", "passthrough")
    except (OSError, subprocess.SubprocessError):
        pass
    return ("-vsync", "0")


def check_encoder() -> None:
    convert("-f", "lavfi", "-i", "color=size=64x64", "-frames:v", "1", "-c:v",
            "libx264", "-pix_fmt", "yuv420p", "-f", "null", "-")


def check_png(path: Path, width: int, height: int) -> None:
    with path.open("rb") as f:
        header = f.read(24)
    if not header.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR") or len(header) != 24:
        raise ValueError(f"{path.name} 不是有效 PNG")
    size = struct.unpack(">II", header[16:])
    if size != (width, height):
        raise ValueError(f"{path.name} 尺寸 {size}，预期 {width}×{height}")


def verify_image(path: Path, width: int, height: int) -> None:
    check_png(path, width, height)
    convert("-i", str(path), "-frames:v", "1", "-f", "null", "-")


def encode(root: Path, output: Path, width: int, height: int) -> dict:
    images = [root / f"{i:03d}.png" for i in range(FRAMES)]
    if sorted(root.glob("*.png")) != images:
        raise ValueError(f"需要连续的 {FRAMES} 张 PNG，从 000.png 开始")
    for image in images:
        check_png(image, width, height)
    return _encode(output, width, height, "-start_number", "0", "-i", str(root / "%03d.png"))


def encode_frames(frames, output: Path, width: int, height: int) -> dict:
    """Quantize ComfyUI RGB frames exactly like SaveImage, without the PNG round trip."""
    import numpy as np
    if tuple(frames.shape) != (FRAMES, height, width, 3):
        raise ValueError(f"视频帧尺寸或数量不符：{tuple(frames.shape)}")
    rgb = np.empty(frames.shape, dtype=np.uint8)
    for index, frame in enumerate(frames):
        pixels = frame * 255.
        np.clip(pixels, 0, 255, out=pixels)
        rgb[index] = pixels
    return _encode(output, width, height, "-f", "rawvideo", "-pixel_format", "rgb24",
                   "-video_size", f"{width}x{height}", "-i", "pipe:0", stdin=memoryview(rgb).cast("B"))


def _encode(output, width, height, *source, stdin=None):
    candidate = output.with_suffix(".partial.mp4")
    try:
        convert("-y", "-framerate", str(FPS), *source, "-frames:v", str(FRAMES),
                "-an", "-c:v", "libx264", "-crf", "17", "-threads", "2",
                "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(candidate), stdin=stdin)
        pixels = convert("-i", str(candidate), "-vf", "scale=64:36:flags=area,format=gray",
                         *sync_args(), "-f", "rawvideo", "-")
        stride = 64 * 36
        if len(pixels) != stride * FRAMES:
            raise ValueError(f"成片解码后不足或超过 {FRAMES} 帧")
        previews = [pixels[i:i+stride] for i in range(0, len(pixels), stride)]
        distinct = len(set(previews))
        # 缩略图平均亮度差过滤恒定画面及微小压缩噪声。语义、运镜仍须人看样片。
        delta = max(sum(abs(a-b) for a, b in zip(previews[0], p)) / stride
                    for p in previews[1:])
        if distinct < 3 or delta < 0.5:
            raise ValueError("画面疑似静止，请检查分镜与动作提示词")
        candidate.replace(output)
        return dict(width=width, height=height, frames=FRAMES, fps=FPS,
                    seconds=FRAMES / FPS, distinct_previews=distinct,
                    max_luma_difference=round(delta, 3))
    finally:
        candidate.unlink(missing_ok=True)
