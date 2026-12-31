"""只连接本机 ComfyUI。任务结果不明确时，禁止自动追加新任务。"""
import http.client
import json
import time
from pathlib import Path
from urllib.parse import quote, urlencode
from uuid import uuid4

from .graphs import STAGES, make_graph


class SubmissionRejected(RuntimeError):
    """ComfyUI 已拒绝工作流，未入队，不自动重试。"""


class GenerationError(RuntimeError):
    """服务端已明确报告执行失败，或已结束但产物不可用。"""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status or {}


class Cancelled(RuntimeError):
    """用户已在 ComfyUI 内中止作业，不能自动重试。"""


class Pending(RuntimeError):
    """任务可能仍在运行，需核对队列。"""


def choices(descriptor):
    if not descriptor:
        return []
    if isinstance(descriptor[0], list):
        return descriptor[0]
    if len(descriptor) > 1 and isinstance(descriptor[1], dict):
        return descriptor[1].get("options", [])
    return []


def resolve_models(spec: dict, info: dict, stages=STAGES) -> dict:
    """按本机节点清单校验，保留 ComfyUI 返回的子目录和分隔符。"""
    models = spec["models"].copy()
    errors = set()
    loaders = {"UNETLoader": ("unet_name", ""), "CLIPLoader": ("clip_name", "_clip"),
               "VAELoader": ("vae_name", "_vae")}
    for stage in stages:
        graph = make_graph(spec, stage, spec["seed"], "placeholder.png")
        for item in graph.values():
            kind, values = item["class_type"], item["inputs"]
            if kind not in info:
                errors.add(f"缺少节点 {kind}")
                continue
            schema = info[kind]["input"]
            required = schema.get("required", {})
            optional = schema.get("optional", {})
            for missing in required.keys() - values.keys():
                errors.add(f"本机 {kind} 还要求参数 {missing}")
            for missing in values.keys() - required.keys() - optional.keys():
                errors.add(f"本机 {kind} 不接受参数 {missing}")
            for field in ("type", "device", "sampler_name", "scheduler"):
                allowed = choices(required.get(field) or optional.get(field))
                if field in values and allowed and values[field] not in allowed:
                    errors.add(f"{kind}.{field} 不支持 {values[field]}")
            if kind in loaders:
                field, suffix = loaders[kind]
                key = ("video" if stage == "video" else "image") + suffix
                name = spec["models"][key]
                available = choices(required.get(field))
                matches = [s for s in available if s.replace("\\", "/").split("/")[-1] == name]
                if name in available:
                    models[key] = name
                elif len(matches) == 1:
                    models[key] = matches[0]
                else:
                    errors.add(("重名模型 " if matches else "缺少模型 ") + name)
    if errors:
        raise ValueError("\n".join(sorted(errors)))
    return models


class Comfy:
    def __init__(self, port: int = 8188):
        self.port = port
        self.client_id = uuid4().hex

    def request(self, path, body=None, content_type="application/json", *, timeout=60):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            conn.request("GET" if body is None else "POST", path, body,
                         {"Content-Type": content_type} if body is not None else {})
            response = conn.getresponse()
            data = response.read()
            if response.status != 200:
                if path == "/prompt" and response.status >= 500:
                    raise Pending(f"提交结果未知，HTTP {response.status}，请核对 ComfyUI 队列")
                message = f"ComfyUI HTTP {response.status} {path} " + data.decode("utf-8", "replace")[:1600]
                if path == "/prompt" and body is not None and response.status == 400:
                    raise SubmissionRejected(message)
                raise RuntimeError(message)
            return data
        except (OSError, http.client.HTTPException) as exc:
            raise ConnectionError(f"无法访问本机 ComfyUI 端口 {self.port} {path}，{exc}") from exc
        finally:
            conn.close()

    def get(self, path, *, timeout=60):
        return json.loads(self.request(path, timeout=timeout))

    def upload(self, path: Path) -> str:
        boundary = uuid4().hex
        header = (f'--{boundary}\r\nContent-Disposition: form-data; name="image"; '
                  f'filename="manai-{uuid4().hex}.png"\r\nContent-Type: image/png\r\n\r\n')
        body = header.encode() + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
        reply = json.loads(self.request("/upload/image", body,
                                        "multipart/form-data; boundary=" + boundary))
        return "/".join(filter(None, [reply.get("subfolder"), reply["name"]]))

    def submit(self, graph: dict) -> str:
        body = json.dumps({"prompt": graph, "client_id": self.client_id}).encode()
        try:
            return json.loads(self.request("/prompt", body))["prompt_id"]
        except (ConnectionError, KeyError, ValueError) as exc:
            raise Pending(f"提交结果未知，请先核对 ComfyUI 队列。{exc}") from exc

    def wait(self, prompt_id: str, timeout: float):
        deadline = time.monotonic() + timeout
        while (remaining := deadline - time.monotonic()) > 0:
            try:
                history = self.get("/history/" + quote(prompt_id, safe=""),
                                   timeout=min(60, remaining))
            except (ConnectionError, ValueError, RuntimeError) as exc:
                raise Pending(f"轮询中断，需核对任务 {prompt_id}。{exc}") from exc
            if prompt_id in history:
                record = history[prompt_id]
                status = record.get("status") or {}
                messages = status.get("messages", [])
                if any(event == "execution_interrupted" for event, _ in messages):
                    raise Cancelled(f"ComfyUI 已中止任务 {prompt_id}")
                if status.get("status_str") == "error":
                    for event, detail in messages:
                        if event == "execution_error":
                            message = str(detail.get("exception_message", detail))[:1500]
                            raise GenerationError(message, status)
                    raise RuntimeError(f"ComfyUI 任务 {prompt_id} 执行未完成，请检查服务日志")
                if status.get("completed"):
                    return record
            time.sleep(min(1.0, max(0, deadline - time.monotonic())))
        raise Pending(f"等待超时，请先在 ComfyUI 核对任务 {prompt_id}")

    def download(self, image: dict, target: Path):
        params = {"filename": image["filename"], "type": "output",
                  "subfolder": image.get("subfolder", "")}
        target.write_bytes(self.request("/view?" + urlencode(params)))
