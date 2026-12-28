"""Read-only adapters for the original, queue and production studio evidence."""
import json
from pathlib import Path
import re
import sys

from local_gpu import BACKEND

sys.path.insert(0, str(BACKEND))
from manai.metrics import checksum
from manai.pipeline import read

RATIOS = ("16:9", "9:16", "1:1")


def studio_project(state):
    """Isolated production contexts contain exactly one workbench project."""
    origin, = state["origins"]
    entry, = [item for item in origin["localStorage"] if item["name"] == "manai.design.v1"]
    library = json.loads(entry["value"])
    project, = library["list"]
    if library["current"] != 0 or not isinstance(project, dict):
        raise ValueError("工作台项目索引无效")
    return project


def batch_path(name):
    if not re.fullmatch(r"p22-(?:(?:custom|studio)-[a-f0-9]{32}|\d{8}-\d{6}-[a-f0-9]{6})", name):
        raise ValueError("批次编号无效")
    root = BACKEND/"runs"/name
    if root.resolve() != root or not root.is_dir():
        raise ValueError("未知批次")
    return root


def review_dir(root):
    directory = root.parent/"p22-reviews"/root.name
    if directory.resolve() != directory:
        raise ValueError("复核目录不能重定向")
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def evidence(root, name):
    path = root/name
    if not path.is_relative_to(root) or path.resolve() != path or not path.is_file():
        raise ValueError(f"文件缺失或路径不符 {name}")
    return path


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{32}", value):
        raise ValueError("无效的任务编号")
    return value


def load_job(root, uid, kind):
    job = read(evidence(root, identifier(uid)+"/job.json"))
    if (job["id"] != uid or job["request"]["id"] != uid or job["status"] != "success"
            or job["kind"] != kind or job["request"]["kind"] != kind):
        raise ValueError(f"任务状态、类型或编号不符 {uid}")
    return job


class Batch:
    def __init__(self, root):
        self.root = root.resolve()
        self.data = data = read(evidence(self.root, "acceptance.json"))
        self.legacy = "jobs" in data and "exports" in data
        self.studio = "versions" in data
        if self.legacy:
            if data["status"] != "pass":
                raise ValueError("旧批次未完成")
        elif data["batch"] != self.root.name or data["status"] != "complete":
            raise ValueError("需要编号一致的完整批次")
        self.config = data.get("config", {})
        if not self.legacy and not self.studio and self.config != read(evidence(self.root, "input.json")):
            raise ValueError("批次配置与原始输入不符")
        self.editions = list(self._editions())

    def _editions(self):
        if self.legacy:
            for export in self.data["exports"]:
                ratio = export["ratio"]
                if ratio not in (1, 2):
                    raise ValueError("旧版画幅不符")
                cut = read(evidence(self.root, f"{ratio}-cut.json"))
                yield dict(ratio=ratio, numbers=[1, 2], cut=cut, file=f"{ratio}.mp4", sha256=export["sha256"])
        else:
            export = self.last("export")
            yield dict(ratio=RATIOS.index(self.config["ratio"]), numbers=self.config["select"],
                       cut=export["request"], file=export["file"], sha256=export["sha256"])

    def last(self, key):
        attempt = self.data["attempts"][key][-1]
        if attempt["status"] != "success":
            raise ValueError(f"阶段未成功 {key}")
        return attempt

    def versions(self, edition, position):
        number = edition["numbers"][position]
        if self.legacy:
            board = edition["cut"]["shots"][position]["board"]
            return [dict(info, id=uid) for uid, info in self.data["jobs"].items()
                    if info["kind"] == "video" and info["board"] == board]
        attempts = self.data["attempts"].get(f"{number}.video", [])
        if self.studio:
            expected = self.data["shots"][str(number)]["takes"]
            actual = [item for item in attempts if item["status"] == "success"]
            if [item["id"] for item in actual] != expected:
                raise ValueError(f"镜头 {number} 版本清单不符")
            return actual
        return attempts[-1:] if attempts and attempts[-1]["status"] == "success" else []

    def board(self, number, uid):
        board = load_job(self.root, uid, "board")
        if self.legacy:
            item = self.data["jobs"][uid]
        else:
            item = next((i for i in self.data["attempts"][f"{number}.board"] if i["id"] == uid), None)
            if not item or item["status"] != "success" or dict(item["request"], id=uid) != board["request"]:
                raise ValueError(f"镜头 {number} 分镜来源不符")
        path = evidence(self.root, uid+"/result.png")
        if checksum(path) != item["sha256"]:
            raise ValueError(f"镜头 {number} 首帧校验值不符")
        return board

    def take(self, item):
        uid = item["id"]
        job = load_job(self.root, uid, "video")
        req = job["request"]
        if self.legacy:
            if any(req[k] != item[k] for k in ("board", "motion", "model")):
                raise ValueError(f"旧任务请求不符 {uid}")
        elif dict(item["request"], id=uid) != req:
            raise ValueError(f"原片任务请求不符 {uid}")
        if req["model"] not in ("wan", "h3") or job["seed"] != item.get("seed", job["seed"]):
            raise ValueError(f"原片模型或种子不符 {uid}")
        return job
