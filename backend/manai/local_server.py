"""Serve the compiled studio and embedded image jobs on the Windows loopback interface."""
import argparse
import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import sys
import threading
import shutil
import select
from tempfile import TemporaryDirectory, TemporaryFile
from zipfile import BadZipFile

from .archive import backup, restore, MAX_ARCHIVE, MAX_JSON

from .sequence import export_cut

from .embedded_probe import BASE, offline
from .local_images import Conflict, EmbeddedImages, ImageQueue
from .local_voice import MAX_REFERENCE, VoiceUnavailable, save_reference

DIST = BASE.parent / "frontend" / "dist"
DEFAULT_HOME = r"D:\ComfyUIV9.5-AiDrawing\ComfyUIV9.5\ComfyUI-V9.5"
JOB_PATH = re.compile(r"/api/images/([a-f0-9]{32})(/cancel|/image\.png)?")
VIDEO_PATH = re.compile(r"/api/videos/([a-f0-9]{32})(/cancel|/delete|/prioritize|/clip\.mp4)?")
VOICE_PATH = re.compile(r"/api/tts/([a-f0-9]{32})(/audio\.wav)?")
TYPES = {".png":"image/png", ".js":"text/javascript", ".css":"text/css"}


class Handler(BaseHTTPRequestHandler):
    timeout = 10

    def log_message(self, fmt, *args):
        pass

    def reply(self, body, code=200, mime=None):
        if not mime:
            mime = "application/json"
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                         "img-src 'self' data: blob:; media-src 'self' blob:; frame-ancestors 'none'")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def clip(self, path):
        size = path.stat().st_size
        first, last = 0, size-1
        requested = self.headers.get("Range")
        if requested:
            match = re.fullmatch(r"bytes=([0-9]{0,16})-([0-9]{0,16})", requested)
            if match and match[1]:
                first = int(match[1])
                if match[2]:
                    last = min(last, int(match[2]))
            elif match and match[2]:
                first = max(0, size-int(match[2]))
            else:
                first = size
            if first > last:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
        with path.open("rb") as stream:
            self.send_response(206 if requested else 200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("Accept-Ranges", "bytes")
            if requested:
                self.send_header("Content-Range", f"bytes {first}-{last}/{size}")
            remaining = last-first+1
            self.send_header("Content-Length", str(remaining))
            self.end_headers()
            stream.seek(first)
            while remaining:
                chunk = stream.read(min(256*1024,remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)

    def export(self, payload):
        if not self.server.export_slot.acquire(blocking=False):
            raise Conflict("已有成片正在导出，请稍后再试")
        try:
            with TemporaryDirectory(dir=self.server.jobs.root) as temp:
                try:
                    result = export_cut(self.server.jobs, payload, Path(temp),
                                        lambda: not select.select([self.connection], [], [], 0)[0],
                                        voice=self.server.jobs.voice)
                except VoiceUnavailable:
                    raise
                except RuntimeError as exc:
                    print(exc, flush=True)
                    raise ValueError("成片编码失败，请检查 FFmpeg 和素材") from exc
                self.send_response(200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(result.stat().st_size))
                self.end_headers()
                with result.open("rb") as stream:
                    shutil.copyfileobj(stream, self.wfile, 256*1024)
        finally:
            self.server.export_slot.release()

    def library(self, payload=None, size=0):
        jobs = self.server.jobs
        if not self.server.export_slot.acquire(blocking=False):
            raise Conflict("正在导出或恢复，请稍后再试")
        try:
            with TemporaryFile(dir=jobs.root) as stream:
                if size:
                    while size:
                        data = self.rfile.read(min(256*1024, size))
                        if not data:
                            raise ValueError("备份上传中断")
                        stream.write(data)
                        size -= len(data)
                    stream.seek(0)
                    return self.reply(restore(jobs, stream))
                backup(jobs, payload, stream)
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(stream.tell()))
                self.end_headers()
                stream.seek(0)
                shutil.copyfileobj(stream, self.wfile, 256*1024)
        except (BadZipFile, KeyError, TypeError, AttributeError, OverflowError, IndexError) as exc:
            raise ValueError("项目库或备份已损坏，请检查原文件") from exc
        finally:
            self.server.export_slot.release()

    def handle_request(self):
        jobs = self.server.jobs
        origin = self.server.origin
        post = self.command == "POST"
        if ("http://" + self.headers.get("Host", "") != origin
                or self.headers.get("Origin", "" if post else origin) != origin
                or self.headers.get("Sec-Fetch-Site") == "cross-site"):
            return self.reply({"error":"仅允许本机同源访问"}, 403)
        path = self.path.partition("?")[0]
        if post:
            size = int(self.headers.get("Content-Length", "0"))
            limit = {"/api/library/backup":MAX_JSON, "/api/library/restore":MAX_ARCHIVE,
                     "/api/export":1_000_000,
                     "/api/tts/references":MAX_REFERENCE}.get(path, 256000)
            if not 0 < size <= limit:
                message = "参考音频不能超过 20 MB" if path == "/api/tts/references" else "请求过大或为空，备份上限 1 GiB"
                return self.reply({"error":message}, 413)
            if path == "/api/library/restore":
                if self.headers.get_content_type() != "application/zip":
                    return self.reply({"error":"请选择项目库 ZIP 文件"}, 415)
                return self.library(size=size)
            if path == "/api/tts/references":
                content_type = self.headers.get_content_type()
                body = self.rfile.read(size)
                if not (content_type.startswith("audio/") or content_type in ("application/octet-stream", "application/ogg")):
                    return self.reply({"error":"请选择音频文件"}, 415)
                return self.reply(save_reference(jobs.root, body, content_type))
            body = self.rfile.read(size)
        match = JOB_PATH.fullmatch(path)
        video = VIDEO_PATH.fullmatch(path)
        voice = VOICE_PATH.fullmatch(path)
        if voice:
            task = jobs.get(voice[1])
            if task["kind"] != "voice":
                raise KeyError
        elif match:
            task = jobs.get(match[1])
            if task["kind"] not in ("character", "board"):
                raise KeyError
        elif video:
            task = jobs.get(video[1])
            if task["kind"] not in ("motion", "video"):
                raise KeyError
        if post:
            if self.headers.get_content_type() != "application/json":
                return self.reply({"error":"请提交 JSON"}, 415)
            payload = json.loads(body)
            if not isinstance(payload, dict):
                raise ValueError("请求格式无效")
            if path == "/api/library/backup":
                return self.library(payload)
            if path == "/api/export":
                return self.export(payload)
            if path == "/api/videos/available":
                return self.reply({"available":jobs.available_videos(payload.get("takes"))})
            if path == "/api/tts":
                return self.reply(jobs.submit(payload, voice=True))
            if path == "/api/videos":
                return self.reply(jobs.submit(payload, video=True))
            if video and video[2] == "/prioritize":
                return self.reply(jobs.prioritize(video[1]))
            if video and video[2] == "/delete":
                return self.reply(jobs.remove_video(video[1]))
            if video and video[2] == "/cancel":
                return self.reply(jobs.cancel(video[1]))
            if path == "/api/images":
                return self.reply(jobs.submit(payload))
            if match and match[2] == "/cancel":
                return self.reply(jobs.cancel(match[1]))
        elif video:
            if not video[2]:
                return self.reply(task)
            if video[2] == "/clip.mp4" and task["kind"] == "video" and task["status"] == "success":
                return self.clip(jobs.result(video[1]))
        elif voice:
            if not voice[2]:
                return self.reply(task)
            if voice[2] == "/audio.wav" and task["status"] == "success":
                audio = jobs.result(voice[1])
                if not audio.is_file():
                    raise FileNotFoundError
                return self.reply(audio.read_bytes(), mime="audio/wav")
        elif match:
            if not match[2]:
                return self.reply(task)
            if match[2] == "/image.png" and task["status"] == "success":
                return self.reply(jobs.image(match[1]).read_bytes(), mime="image/png")
        elif path == "/":
            html = (DIST / "index.html").read_text(encoding="utf-8")
            html = html.replace("</head>", '<meta name="manai-local" content="images"></head>')
            return self.reply(html.encode(), mime="text/html; charset=utf-8")
        elif path.startswith("/assets/"):
            # A rebuild can replace the hashed bundle during a long render.
            for asset in (DIST / "assets").glob("*"):
                if (path == "/assets/"+asset.name and asset.suffix in TYPES
                        and asset.is_file() and not asset.is_symlink()):
                    return self.reply(asset.read_bytes(), mime=TYPES[asset.suffix])
        self.reply({"error":"任务或资源不存在"}, 404)

    def do_GET(self):
        try:
            self.handle_request()
        except Conflict as exc:
            self.reply({"error":str(exc)}, 409)
        except VoiceUnavailable as exc:
            self.reply({"error":str(exc)[:320]}, 503)
        except (ValueError, RecursionError) as exc:
            self.reply({"error":str(exc)[:200]}, 400)
        except (KeyError, FileNotFoundError):
            self.reply({"error":"任务或图片不存在"}, 404)
        except ConnectionError:
            pass
        except OSError:
            self.reply({"error":"读写失败，请检查存储空间"}, 500)

    do_POST = do_GET


def create_server(root, port):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    try:
        server.origin = f"http://127.0.0.1:{server.server_port}"
        server.jobs = ImageQueue(root)
        server.export_slot = threading.Lock()
        return server
    except BaseException:
        server.server_close()
        raise


async def serve(opts):
    root = opts.root.resolve()
    for name in ("user", "temp", "cuda"):
        (root / name).mkdir(parents=True, exist_ok=True)
    os.environ.update(HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1", DO_NOT_TRACK="1",
                      TRANSFORMERS_OFFLINE="1", OTEL_SDK_DISABLED="true", CUDA_CACHE_PATH=str(root/"cuda"))
    with create_server(root, opts.port) as server:
        # Bind only our local listener first. No outbound sockets or new IP listeners in Python.
        sys.addaudithook(offline)
        worker = EmbeddedImages(opts.comfy.resolve(), root)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        print(server.origin, "PID", os.getpid(), flush=True)
        try:
            await server.jobs.consume(worker)
        finally:
            server.shutdown()
            worker.release()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--comfy", type=Path, default=os.getenv("MANAI_COMFYUI", DEFAULT_HOME))
    parser.add_argument("--root", type=Path, default=BASE/"runs"/"local")
    parser.add_argument("--port", type=int, default=4175)
    parser.add_argument("--batch-worker", action="store_true")
    opts = parser.parse_args()
    if not (opts.comfy / "execution.py").is_file():
        parser.error("请设置 MANAI_COMFYUI 指向 ComfyUI 目录")
    if not (DIST / "index.html").is_file():
        parser.error("请先在 frontend 执行 npm run build")
    try:
        if opts.batch_worker:
            from .batch_lock import exclusive
            with exclusive(opts.root.resolve().parent/"p22-worker.lock"):
                asyncio.run(serve(opts))
        else:
            asyncio.run(serve(opts))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
