"""Render the adopted cut. Clients identify saved jobs, never files or FFmpeg options."""
import os
from pathlib import Path

from .local_images import KEY, Conflict
from .media import convert
from .graphs import FPS

SIZES = ((1280, 720), (720, 1280), (900, 900))


def resolve(jobs, shot, ratio):
    if not isinstance(shot, dict) or set(shot) - {"board","clip","seconds","caption","offset","tail"}:
        raise ValueError("无效的镜头")
    board, clip = shot.get("board"), shot.get("clip")
    for key in [board] + ([clip] if clip is not None else []):
        if not isinstance(key, str) or not KEY.fullmatch(key):
            raise ValueError("素材编号无效")
    seconds, caption = shot.get("seconds"), shot.get("caption")
    offset = shot.get("offset", 0)
    if (type(seconds) is not int or not 2 <= seconds <= 10 or not isinstance(caption, str)
            or len(caption) > 80 or shot.get("tail","hold") not in ("hold","loop")
            or type(offset) not in (int,float) or not 0 <= offset <= max(0,5-seconds)):
        raise ValueError("请检查字幕、入点和时长")
    caption.encode("utf-8")
    with jobs.lock:
        image = jobs.jobs.get(board)
        if (not image or image["kind"] != "board" or image["status"] != "success"
                or image["request"]["ratio"] != ratio):
            raise Conflict("分镜尚未完成或画幅不符")
        if clip:
            take = jobs.jobs.get(clip)
            if (not take or take["kind"] != "video" or take["status"] != "success"
                    or take["request"]["board"] != board):
                raise Conflict("视频与当前分镜不符，请重新选择版本")
        source = jobs.result(clip or board)
        if not source.is_file():
            raise Conflict("所选素材已丢失，请检查版本")
    return source


def caption_image(text, size, path):
    from PIL import Image, ImageDraw, ImageFont
    w, h = size
    canvas = Image.new("RGBA", size)
    draw = ImageDraw.Draw(canvas)
    fonts = Path(os.getenv("WINDIR", "C:/Windows"))/"Fonts"
    choices = [os.getenv("MANAI_FONT"), fonts/"msyhbd.ttc", fonts/"simhei.ttf", fonts/"simsun.ttc",
               "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"]
    font_path = next((str(p) for p in choices if p and Path(p).is_file()), None)
    if not font_path:
        raise ValueError("找不到中文字幕字体，请设置 MANAI_FONT")
    scale = 34 if w >= 1200 else 28
    font = ImageFont.truetype(font_path,scale)
    lines = [""]
    for c in text.strip():
        if c == "\n" or draw.textlength(lines[-1]+c, font) > w*.89:
            if lines[-1]:
                lines.append("")
        if c not in "\r\n":
            lines[-1] += c
    for index, line in enumerate(reversed(lines)):
        draw.text((w//2, h*.92-index*scale*1.35), line, font=font, anchor="ms",
                  fill="white", stroke_width=2, stroke_fill=(15,12,31,235))
    canvas.save(path)


def segment(source, shot, size, target):
    w,h = size
    args = ["-y"]
    if not shot.get("clip"):
        args.extend(["-loop","1","-framerate",str(FPS)])
    elif shot.get("tail")=="loop" and shot["seconds"] > 5:
        args.extend(["-stream_loop","-1"])
    elif shot.get("offset"):
        args.extend(["-ss",str(shot["offset"])])
    args.extend(["-i",str(source)])
    filters = (f"fps={FPS},scale={w}:{h}:force_original_aspect_ratio=decrease,"
               f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,tpad=stop_mode=clone:stop_duration=10")
    if shot["caption"].strip():
        overlay = target.with_suffix(".png")
        caption_image(shot["caption"],size,overlay)
        args.extend(["-i",str(overlay),"-filter_complex",f"[0:v]{filters}[base];[base][1:v]overlay=0:0"])
    else:
        args.extend(["-vf",filters])
    convert(*args, "-frames:v",str(shot["seconds"]*FPS),"-an","-c:v","libx264",
            "-preset","veryfast","-crf","17","-pix_fmt","yuv420p","-threads","2",str(target))


def export_cut(jobs, payload, directory, connected=lambda: True):
    ratio, shots = payload.get("ratio"), payload.get("shots")
    if (set(payload) != {"ratio","shots"} or type(ratio) is not int or ratio not in range(3)
            or not isinstance(shots,list) or not 1 <= len(shots) <= 120):
        raise ValueError("请选择 1 至 120 个已完成的镜头")
    sources = [resolve(jobs, shot, ratio) for shot in shots]
    manifest = directory/"cut.txt"
    with manifest.open("w",encoding="ascii") as file:
        for i,(shot,source) in enumerate(zip(shots,sources)):
            if not connected():
                raise ConnectionAbortedError
            target = directory/f"{i}.mp4"
            segment(source, shot, SIZES[ratio],target)
            file.write(f"file '{target.name}'\n")
    result = directory/"movie.mp4"
    convert("-f","concat","-safe","1","-i",manifest.name,"-c","copy","-an",
            "-movflags","+faststart",result.name,cwd=directory)
    return result
