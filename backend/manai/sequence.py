"""Render the adopted cut. Clients identify saved jobs, never files or FFmpeg options."""
from concurrent.futures import ThreadPoolExecutor, as_completed
import os
from pathlib import Path
import threading

from .local_images import KEY, Conflict
from .local_voice import audio_duration
from .media import convert
from .graphs import FPS

SIZES = ((1280, 720), (720, 1280), (900, 900))


def resolve(jobs, shot, ratio):
    if not isinstance(shot, dict) or set(shot) - {"board","clip","seconds","caption","offset","tail","voice"}:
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


def segment(source, shot, size, target, audio=None, audio_track=False):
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
    has_caption = bool(shot["caption"].strip())
    if has_caption:
        overlay = target.with_suffix(".png")
        caption_image(shot["caption"],size,overlay)
        args.extend(["-i",str(overlay)])
    audio_index = 1 + (1 if has_caption else 0)
    if audio is not None:
        args.extend(["-i", str(audio)])
    elif audio_track:
        args.extend(["-f","lavfi","-t",str(shot["seconds"]),"-i","anullsrc=r=48000:cl=stereo"])
    if audio is not None or audio_track:
        if has_caption:
            video = f"[0:v]{filters}[base];[base][1:v]overlay=0:0[v]"
        else:
            video = f"[0:v]{filters}[v]"
        sound = (f"[{audio_index}:a]apad=whole_dur={shot['seconds']},"
                 f"atrim=0:{shot['seconds']},asetpts=PTS-STARTPTS[a]")
        convert(*args, "-filter_complex", f"{video};{sound}", "-map", "[v]", "-map", "[a]",
                "-frames:v", str(shot["seconds"]*FPS), "-t", str(shot["seconds"]),
                "-c:v","libx264","-preset","veryfast","-crf","17","-pix_fmt","yuv420p",
                "-threads","2","-c:a","aac","-b:a","128k","-ar","48000","-ac","2",str(target))
        return
    if has_caption:
        args.extend(["-filter_complex",f"[0:v]{filters}[base];[base][1:v]overlay=0:0"])
    else:
        args.extend(["-vf",filters])
    convert(*args, "-frames:v",str(shot["seconds"]*FPS),"-an","-c:v","libx264",
            "-preset","veryfast","-crf","17","-pix_fmt","yuv420p","-threads","2",str(target))


def export_cut(jobs, payload, directory, connected=lambda: True, voice=None):
    ratio, shots = payload.get("ratio"), payload.get("shots")
    if (set(payload) != {"ratio","shots"} or type(ratio) is not int or ratio not in range(3)
            or not isinstance(shots,list) or not 1 <= len(shots) <= 120):
        raise ValueError("请选择 1 至 120 个已完成的镜头")
    sources = [resolve(jobs, shot, ratio) for shot in shots]
    has_audio = any(shot.get("voice") and shot["caption"].strip() for shot in shots)
    if has_audio and voice is None:
        raise ValueError("当前服务未启用配音")
    audio_by_index = {}
    voiced = [(i, shot) for i, shot in enumerate(shots)
              if shot.get("voice") and shot["caption"].strip()]
    stop = threading.Event()

    def cancelled():
        if stop.is_set():
            return True
        if connected():
            return False
        stop.set()
        return True

    for clone in (False, True):
        group = [(i, shot) for i, shot in voiced
                 if (isinstance(shot["voice"], dict)
                     and shot["voice"].get("mode") == "clone") == clone]
        if not group:
            continue
        if cancelled():
            raise ConnectionAbortedError
        if len(group) == 1:
            index, shot = group[0]
            audio_by_index[index] = voice(
                shot["caption"], shot["voice"], cancelled=cancelled)
            continue

        def speak(item):
            if cancelled():
                raise ConnectionAbortedError
            return item[0], voice(item[1]["caption"], item[1]["voice"], cancelled=cancelled)

        with ThreadPoolExecutor(max_workers=min(4, len(group))) as pool:
            futures = [pool.submit(speak, item) for item in group]
            try:
                for future in as_completed(futures):
                    index, path = future.result()
                    audio_by_index[index] = path
            except BaseException:
                stop.set()
                for future in futures:
                    future.cancel()
                raise
    manifest = directory/"cut.txt"
    with manifest.open("w",encoding="ascii") as file:
        for i,(shot,source) in enumerate(zip(shots,sources)):
            if not connected():
                raise ConnectionAbortedError
            audio = None
            if shot.get("voice") and shot["caption"].strip():
                audio = audio_by_index[i]
                if audio is None:
                    raise ValueError("配音生成失败")
                seconds = audio_duration(audio)
                if seconds > shot["seconds"] + .05:
                    raise ValueError(f"第 {i+1} 镜配音 {seconds:.1f} 秒，超过镜头 {shot['seconds']} 秒；请延长镜头或缩短台词")
            target = directory/f"{i}.mp4"
            segment(source, shot, SIZES[ratio], target, audio=audio, audio_track=has_audio)
            file.write(f"file '{target.name}'\n")
    result = directory/"movie.mp4"
    audio = ["-c:a","aac","-b:a","128k","-ar","48000","-ac","2"] if has_audio else []
    convert("-f","concat","-safe","1","-i",manifest.name,"-c:v","copy",*audio,
            "-movflags","+faststart",result.name,cwd=directory)
    return result
