"""Decode a downloaded cut and check the requested subtitle on every frame."""
from io import BytesIO
from pathlib import Path
import sys
import re

import av
import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from manai.graphs import FPS
from manai.media import convert, sync_args
from manai.sequence import SIZES, caption_image


class MediaError(ValueError):
    def __init__(self, reason, *, frame=None, shot=None, **data):
        self.details = dict(reason=reason, frame=frame, shot=shot, **data)
        location = (f"，帧 {frame}" if frame is not None else "") + (f"，镜头 {shot}" if shot else "")
        super().__init__(reason + location)


def _decode(path, seconds, size=None, on_frame=None):
    count = 0
    try:
        with av.open(str(path)) as movie:
            audio = len(movie.streams.audio)
            if size and audio:
                raise MediaError("导出应为静音，发现音轨")
            if len(movie.streams.video) != 1:
                raise MediaError("需要单一视频轨")
            brand = movie.metadata.get("major_brand", "").strip().lower()
            if size and ("mp4" not in movie.format.name.split(",") or brand.startswith(("qt", "3g"))):
                raise MediaError("需要 MP4 容器")
            video = movie.streams.video[0]
            codec = video.codec_context.name
            if size and codec != "h264":
                raise MediaError("需要 H.264")
            width, height = video.width, video.height
            if size and (width, height) != size:
                raise MediaError(f"尺寸不符，预期 {size[0]}×{size[1]}", actual=[width, height])
            for frame in movie.decode(video=0):
                if frame.is_corrupt:
                    raise MediaError("损坏帧", frame=count)
                timestamp = frame.pts * frame.time_base * FPS if frame.pts is not None else None
                if timestamp != count:
                    raise MediaError("时间戳不符", frame=count,
                                     delta=None if timestamp is None else float(timestamp-count))
                if (frame.width, frame.height) != (width, height):
                    raise MediaError("尺寸变化", frame=count)
                gray = frame.to_ndarray(format="gray")
                # Ignore subtitles when detecting a black flash.
                if gray[:height*2//3].max() <= 8:
                    raise MediaError("异常黑屏", frame=count)
                if count >= seconds*FPS:
                    raise MediaError("时长或帧数超出预期", frame=count)
                if on_frame:
                    on_frame(count, gray)
                count += 1
            if (count != seconds*FPS or video.duration is None or video.duration * video.time_base != seconds):
                raise MediaError("时长或帧数不符", frame=count, expected=seconds*FPS, actual=count)
            if video.average_rate != FPS:
                raise MediaError(f"帧率应为 {FPS}")
    except (av.error.FFmpegError, OSError) as exc:
        raise MediaError(f"文件损坏或无法解码 {path.name}", frame=count) from exc
    return dict(codec=codec, width=width, height=height, fps=FPS, frames=count,
                seconds=seconds, audio_streams=audio)


def inspect_source(path):
    return _decode(path, 5)


def check_pictures(path, shots, ratio, *, issues=None):
    """Compare each frame with the adopted source, outside expected subtitle glyphs."""
    w, h = SIZES[ratio]

    def frames(source):
        pixels = convert("-i", str(source), "-vf",
                         f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,"
                         "scale=64:64:flags=area,format=rgb24", *sync_args(), "-f", "rawvideo", "-")
        return np.frombuffer(pixels, np.uint8).reshape(-1,64,64,3).astype(np.int16)

    actual = frames(path)
    expected = sum(s["seconds"] for s in shots)*FPS
    if len(actual) != expected:
        raise MediaError("导出画面帧数不符", frame=min(expected, len(actual)), actual=len(actual))
    # Exclude the union of subtitle masks so a permitted ±1 frame shift does not
    # produce a false picture mismatch. Preserve the rest of the lower third.
    visible = np.ones((64,64), dtype=bool)
    for text in {shot.get("caption", "").strip() for shot in shots} - {""}:
        alpha = _caption(text, (w,h)).getchannel("A")
        visible &= np.asarray(alpha.resize((64,64), Image.Resampling.BOX)) == 0
    if not visible.any():
        raise MediaError("字幕遮蔽全部画面")
    start, worst = 0, 0.
    for pos, shot in enumerate(shots, 1):
        clip = shot.get("clip")
        source = path.parent/(clip or shot["board"])/("result.mp4" if clip else "result.png")
        try:
            original = frames(source)
        except (OSError, RuntimeError) as exc:
            raise MediaError("原画面无法解码", shot=pos, frame=start) from exc
        if len(original) != (120 if clip else 1):
            raise MediaError("原片帧数不符", shot=pos, frame=start, actual=len(original))
        indices = np.arange(shot["seconds"] * FPS) + round(shot.get("offset", 0) * FPS)
        indices = indices % len(original) if shot.get("tail") == "loop" else indices.clip(max=len(original)-1)
        output = actual[start:start+len(indices), visible]
        reference = original[indices][:, visible]
        error = np.abs(output - reference)
        delta = error.mean(axis=(1,2))
        # Allow small colour changes introduced by the second H.264 encode.
        wrong = delta > 3
        if clip:
            # A small moving object can vanish into the full-frame mean. Compare only
            # clearly changing pixels. A planned hold has no change in the reference.
            moving = np.abs(np.diff(reference, axis=0)).max(axis=2) >= 12
            for here, neighbor in ((slice(1,None), slice(None,-1)), (slice(None,-1), slice(1,None))):
                aligned = (error[here].sum(axis=2) * moving).sum(axis=1)
                adjacent = (np.abs(output[here] - reference[neighbor]).sum(axis=2) * moving).sum(axis=1)
                wrong[here] |= (moving.sum(axis=1) >= 4) & (adjacent * 3 < aligned)
        if wrong.any():
            first = int(np.flatnonzero(wrong)[0])
            problem = MediaError("导出画面偏离所选素材", shot=pos, frame=start+first,
                                 expected_source_frame=int(indices[first]), rgb_error=round(float(delta[first]),3),
                                 affected_frames=(np.flatnonzero(wrong)+start).tolist())
            if issues is None:
                raise problem
            issues.append(problem.details)
        worst = max(worst, float(delta.max()))
        start += len(indices)
    return round(worst, 3)


def _caption(text, size):
    png = BytesIO()
    png.name = "caption.png"
    caption_image(text, size, png)
    image = Image.open(png)
    box = image.getbbox()
    w, h = size
    # Explicit line breaks can push entire lines off-canvas before alpha bounds are measured.
    if 1.35*(34 if w >= 1200 else 28)*(len(text.splitlines())-1) > h*.87:
        raise ValueError("字幕超出画幅安全区域")
    if not box or box[0] < w*.05 or box[1] < h*.05 or box[2] > w*.95 or box[3] > h*.95:
        raise ValueError("字幕超出画幅安全区域")
    return image


def caption_pixels(text, size):
    rgba = np.asarray(_caption(text, size))
    # Solid interiors and outlines survive H.264 even on white or black backgrounds.
    solid = rgba[:, :, 3] >= 230
    ink = np.flatnonzero(solid & (rgba[:, :, 0] >= 245))
    border = np.flatnonzero(solid & (rgba[:, :, 0] <= 25))
    if not len(ink) or not len(border):
        raise ValueError(f"字幕没有可验证的字形 {text!r}")
    return ink, border


def _caption_boundaries(labels, observed, scores, issues):
    # Identical consecutive captions have no visible transition to measure.
    def changes(values):
        return [(i, value) for i, value in enumerate(values) if not i or value != values[i-1]]

    wanted = changes(labels)
    actual = changes(observed)
    boundaries = {0: 0, len(labels):len(labels)}
    for (expected, text), (found, visible) in zip(wanted, actual):
        delta = found - expected
        if text != visible or abs(delta) > 1:
            pos = min(expected, found)
            problem = MediaError(f"字幕不符，期望 {text!r}，检测 {visible!r}，偏差 {delta} 帧",
                                 frame=pos, delta=delta, expected=expected, actual=found, score=scores[pos])
            if issues is None or text != visible:
                raise problem
            issues.append(problem.details)
        boundaries[expected] = found
    if len(wanted) != len(actual):
        frame = (wanted if len(wanted) > len(actual) else actual)[min(len(wanted),len(actual))][0]
        raise MediaError("字幕缺失或异常切换", frame=frame, delta=None)
    return boundaries


def inspect_export(path, shots, ratio, *, standard=False, issues=None):
    size = SIZES[ratio]
    seconds = sum(shot["seconds"] for shot in shots)
    if standard and seconds != (30 if ratio == 0 else 10):
        raise MediaError("标准成片时长不符", actual=seconds)
    masks, labels, captions = {}, [], []
    observed, scores = [], []
    for i, shot in enumerate(shots, 1):
        text = shot["caption"].strip()
        if standard and not re.search(r"[\u3400-\u9fff]", text):
            raise MediaError("缺少中文字幕", shot=i, frame=len(labels))
        if text and text not in masks:
            try:
                masks[text] = caption_pixels(text, size)
            except ValueError as exc:
                raise MediaError(str(exc), shot=i, frame=len(labels)) from exc
        start = len(labels)
        labels.extend([text] * (shot["seconds"] * FPS))
        captions.append(dict(shot=i, start_frame=start, end_frame=len(labels), caption=text))

    def record(count, gray):
        pixels = gray.ravel()
        matches = {key: min(float((pixels[ink] > 180).mean()), float((pixels[border] < 90).mean()))
                   for key, (ink, border) in masks.items()}
        best = max(matches, key=matches.get, default="")
        score = matches.get(best, 0.)
        observed.append(best if score >= .99 else "<残缺字幕>" if score > .9 else "")
        scores.append(score)

    try:
        result = _decode(path, seconds, size, record)
        boundaries = _caption_boundaries(labels, observed, scores, issues)
        for issue in issues or []:
            issue["shot"] = next(c["shot"] for c in captions if c["end_frame"] > issue["frame"])
    except MediaError as exc:
        frame = exc.details["frame"]
        if frame is None:
            raise
        index = next((c["shot"] for c in captions if c["end_frame"] > frame), len(shots))
        raise MediaError(**{**exc.details, "shot": index}) from exc

    for caption in captions:
        start, end = caption["start_frame"], caption["end_frame"]
        left, right = boundaries.get(start), boundaries.get(end)
        caption.update(observed_start=left, observed_end=right,
                       start_delta=left-start if left is not None else None,
                       end_delta=right-end if right is not None else None,
                       min_match=min(scores[left if left is not None else start:right or end])
                       if caption["caption"] else None)
    return dict(**result, captions=captions)
