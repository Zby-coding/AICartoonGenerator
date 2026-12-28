"""Local P2.2 batch planner and queue runner. Completion is not formal acceptance."""
import argparse
from contextlib import contextmanager
import hashlib
from http.client import HTTPConnection
import json
import shutil
import subprocess

import av
from PIL import Image
import os
from pathlib import Path
import re
import sys
import time
from uuid import uuid4

from p22_performance import diagnose
from local_gpu import BACKEND, loopback_only, start, stop

sys.path.insert(0, str(BACKEND))
from manai.metrics import checksum
from manai.batch_lock import exclusive
from manai.local_images import SIZES, validate
from manai.local_video import canvas
from manai.sequence import SIZES as EXPORT_SIZES
from manai.pipeline import read, save

RATIOS = ("16:9", "9:16", "1:1")
MODELS = ("wan", "h3")
STAGES = ("board", "motion", "video", "adopt")


def board(config, number, portrait):
    shot = config["shots"][number-1]
    req = dict(kind="board", style=config["style"], character=config["character"],
               prompt=shot["prompt"], ratio=RATIOS.index(config["ratio"]))
    if "cue" in shot:
        req["cue"] = shot["cue"]
    if shot.get("cue", {}).get("presence", "actor") in ("actor", "back"):
        req["reference"] = portrait
    return req


def plan(config):
    fields = {"story", "character", "style", "ratio", "model", "shots", "select"}
    if not isinstance(config, dict) or set(config) != fields:
        raise ValueError(f"配置字段应为 {sorted(fields)}")
    for field, limit in (("story", 20100), ("character", 550)):
        text = config[field]
        if not isinstance(text, str) or not text.strip() or len(text) > limit:
            raise ValueError(f"{field} 需要 1～{limit} 字")
    for field, choices in (("style", ("anime", "film")), ("ratio", RATIOS), ("model", MODELS)):
        if config[field] not in choices:
            raise ValueError(f"{field} 请选择 {choices}")
    shots = config["shots"]
    if not isinstance(shots, list) or not 1 <= len(shots) <= 120:
        raise ValueError("shots 需要 1～120 个镜头")
    for i, shot in enumerate(shots, 1):
        try:
            if not isinstance(shot, dict) or set(shot) - {"prompt", "cue", "caption", "model"}:
                raise ValueError("仅支持 prompt、cue、caption、model")
            if shot.get("model", config["model"]) not in MODELS:
                raise ValueError("model 无效")
            if not isinstance(shot.get("caption", ""), str) or len(shot.get("caption", "")) > 80:
                raise ValueError("caption 最长 80 字")
            if "cue" in shot and not isinstance(shot["cue"], dict):
                raise ValueError("cue 无效")
            validate(dict(board(config, i, "0"*32), id="1"*32))
        except (KeyError, ValueError) as exc:
            raise ValueError(f"shots[{i}] {exc}") from exc
    selected = config["select"]
    if (not isinstance(selected, list) or not selected
            or any(type(i) is not int or not 1 <= i <= len(shots) for i in selected)
            or len(set(selected)) != len(selected)):
        raise ValueError("select 镜号应从 1 开始且不重复、不越界")
    return ["character", *(f"{i}.{stage}" for i in selected for stage in STAGES), "export"]


def create(runs, config):
    stages = plan(config)
    root = runs.resolve() / ("p22-custom-" + uuid4().hex)
    root.mkdir(parents=True)
    save(root/"input.json", config)
    save(root/"acceptance.json", dict(batch=root.name, config=config, plan=stages,
                                     status="planned", attempts={key: [] for key in stages}, errors=[]))
    return root


def dependencies(key, config):
    if key == "character":
        return []
    if key == "export":
        return [f"{i}.adopt" for i in config["select"]]
    number, stage = key.split(".")
    if stage == "board":
        return ["character"] if "reference" in board(config, int(number), "") else []
    if stage == "motion":
        return [number+".board"]
    if stage == "video":
        return [number+".board", number+".motion"]
    return [number+".board", number+".video"]


def sources(report, key):
    return {dep: report["attempts"][dep][-1]["id"] for dep in dependencies(key, report["config"])}


def identity(report, key, index, req, inputs):
    payload = [report["batch"], key, index, req, inputs]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:32]


def inspect_stage(root, report, key, actions):
    attempts = report["attempts"][key]
    if any(actions[dep] != "keep" for dep in dependencies(key, report["config"])):
        return "waiting"
    if not attempts:
        return "start"
    item = attempts[-1]
    if item["sources"] != sources(report, key):
        return "rebuild"
    req = request_for(root, report, key)
    if req != item["request"]:
        raise ValueError(f"{key} 来源或参数不符")
    uid = item["id"]
    path = root/item["file"]
    if "kind" in req:
        job_path = root/uid/"job.json"
        if not job_path.is_file():
            return "retry"
        job = read(job_path)
        if job["status"] == "queued":
            return "queued"
        if job["status"] in ("running", "cancelling"):
            return "interrupted"
        if job["status"] != "success":
            return "retry"
        if "seed" in item and job.get("seed") != item["seed"]:
            raise ValueError(f"{key} 种子不符")
    try:
        if "sha256" in item:
            digest = checksum(path)
        else:
            digest = check_output(path, req)
        if "kind" in req and job.get("sha256", digest) != digest:
            return "retry"
        if req.get("kind") == "motion" and job.get("description") != path.read_text("utf8"):
            return "retry"
    except (OSError, ValueError, EOFError, StopIteration):
        return "retry"
    if "sha256" in item:
        return "keep" if item["sha256"] == digest and item["status"] == "success" else "retry"
    if item["status"] not in ("running", "unverified"):
        return "retry"
    return "recover"


def inspect_run(root, report):
    if report.get("batch") != root.name or report["plan"] != plan(report["config"]):
        raise ValueError("批次或项目计划不符")
    if read(root/"input.json") != report["config"]:
        raise ValueError("原始配置不符")
    known = {}
    for key in report["plan"]:
        for index, item in enumerate(report["attempts"][key]):
            uid = identity(report, key, index, item["request"], item["sources"])
            if item["id"] != uid or item["file"] != output_file(key, uid):
                raise ValueError(f"{key} 任务来源不符")
            file = root/item["file"]
            if file.resolve() != file:
                raise ValueError(f"{key} 素材路径不符")
            known[uid] = (key, item)
    pending = []
    for path in root.glob("*/job.json"):
        uid = path.parent.name
        if not re.fullmatch("[a-f0-9]{32}", uid):
            continue
        if uid not in known or path.resolve() != path:
            raise ValueError("未知项目任务")
        key, item = known[uid]
        job = read(path)
        if (job.get("id") != uid or job.get("kind") != item["request"].get("kind")
                or job.get("request") != dict(item["request"], id=uid)):
            raise ValueError(f"{key} 任务来源不符")
        if job["status"] == "queued" and ("sha256" in item or (root/item["file"]).exists()):
            raise ValueError(f"{key} 拒绝覆盖已有版本")
        if job["status"] == "queued" and job["kind"] in ("motion", "video"):
            pending.append((key, uid))
    actions = {}
    for key in report["plan"]:
        actions[key] = inspect_stage(root, report, key, actions)
    for key, uid in pending:
        if actions[key] != "queued" or report["attempts"][key][-1]["id"] != uid:
            raise ValueError(f"{key} 队列任务来源失效")
    return actions


def status(root):
    report = read(root/"acceptance.json")
    if "batch" in report:
        report["active"] = False
        if (root/"driver.lock").is_file():
            try:
                with exclusive(root/"driver.lock"):
                    pass
            except ValueError:
                report["active"] = True
        if report["active"]:
            actions = {}
            for key, attempts in report["attempts"].items():
                state = attempts[-1]["status"] if attempts else "waiting"
                if state == "running" and (root/attempts[-1]["id"]/"job.json").is_file():
                    state = read(root/attempts[-1]["id"]/"job.json")["status"]
                actions[key] = state
        else:
            actions = inspect_run(root, report)
        if report["status"] == "complete":
            actions = {k: "keep" if v == "keep" else "read-only" for k, v in actions.items()}
        report["next"] = actions
        report["retries"] = {k: max(0, len(v)-1) for k, v in report["attempts"].items()}
    return report


@contextmanager
def local_service(root):
    with local_worker(root) as (_, url):
        yield url


@contextmanager
def local_worker(root, port=0):
    proc, url = start(port, root=root, batch_worker=True)
    try:
        yield proc, url
    except BaseException:
        if proc.poll() is None:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], check=False)
        raise
    finally:
        stop(proc)


def api(url, path, payload=None, download=None):
    conn = HTTPConnection(url.removeprefix("http://"), timeout=600)
    try:
        body = json.dumps(payload).encode() if payload else None
        conn.request("POST" if body else "GET", "/api/"+path, body,
                     {"Content-Type": "application/json", "Origin": url})
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError(response.read().decode()[:500])
        if download:
            temporary = download.with_suffix(".part")
            with temporary.open("wb") as output:
                shutil.copyfileobj(response, output)
            if temporary.stat().st_size != int(response.getheader("Content-Length")):
                raise ValueError("导出下载不完整")
            temporary.replace(download)
        else:
            return json.load(response)
    finally:
        conn.close()


def request_for(root, report, key):
    config = report["config"]
    inputs = {dep: report["attempts"][dep][-1] for dep in dependencies(key, config)}

    if key == "character":
        return dict(kind=key, prompt=config["story"], style=config["style"], character=config["character"])
    if key == "export":
        return dict(ratio=RATIOS.index(config["ratio"]),
                    shots=[item["request"] for item in inputs.values()])
    number, stage = key.split(".")
    shot = config["shots"][int(number)-1]
    if stage == "board":
        return board(config, int(number), inputs["character"]["id"] if inputs else None)
    source = inputs[number+".board"]["id"]
    if stage == "motion":
        return dict(kind=stage, board=source, seconds=5)
    if stage == "video":
        motion = (root/inputs[number+".motion"]["file"]).read_text("utf8")
        return dict(kind=stage, board=source, motion=motion, model=shot.get("model", config["model"]))
    return dict(board=source, clip=inputs[number+".video"]["id"], seconds=5, caption=shot.get("caption", ""))


def output_file(key, uid):
    stage = key.split(".")[-1]
    if stage in ("adopt", "export"):
        return uid + (".json" if stage == "adopt" else ".mp4")
    return uid + "/" + {"motion": "motion.txt", "video": "result.mp4"}.get(stage, "result.png")


def check_output(path, request):
    if path.suffix == ".mp4":
        if "shots" in request:
            size = EXPORT_SIZES[request["ratio"]]
            seconds = sum(s["seconds"] for s in request["shots"])
        else:
            size = canvas(path.parent.parent/request["board"], request["model"])
            seconds = 5
        with av.open(str(path)) as media:
            if len(media.streams.video) != 1:
                raise ValueError("需要单一视频流")
            track = media.streams.video[0]
            if (track.width, track.height) != size or track.average_rate != 24:
                raise ValueError("画幅或帧率不符")
            if sum(1 for _ in media.decode(video=0)) != seconds*24:
                raise ValueError("视频帧数不完整")
    elif path.suffix == ".png":
        with Image.open(path) as image:
            expected = (640, 640) if request["kind"] == "character" else SIZES[request["ratio"]]
            if image.size != expected:
                raise ValueError("图片画幅不符")
            image.load()
    elif path.suffix == ".txt":
        motion = path.read_text("utf8")
        if not motion.strip() or len(motion) > 1200:
            raise ValueError("动作文本无效")
    elif read(path) != request:
        raise ValueError("采用记录不一致")
    return checksum(path)


def perform(url, root, report, key, action):
    req = request_for(root, report, key)
    attempts = report["attempts"][key]
    if action == "recover" or (action == "queued" and req.get("kind") in ("motion", "video")):
        item = attempts[-1]
    else:
        inputs = sources(report, key)
        uid = identity(report, key, len(attempts), req, inputs)
        if (root/uid).exists() or (root/output_file(key, uid)).exists():
            raise ValueError(f"{key} 拒绝覆盖未关联的历史版本")
        item = dict(id=uid, request=req, sources=inputs, file=output_file(key, uid), status="running",
                    reason=action)
        attempts.append(item)
        save(root/"acceptance.json", report)
    uid = item["id"]
    path = root/item["file"]
    if action == "recover":
        if "kind" in req:
            item["seed"] = read(root/uid/"job.json")["seed"]
    elif key == "export":
        api(url, "export", req, path)
    elif key.endswith(".adopt"):
        save(path, req)
    else:
        endpoint = "videos" if req["kind"] in ("motion", "video") else "images"
        job = api(url, endpoint, dict(req, id=uid))
        deadline = time.monotonic()+10800
        while job["status"] in ("queued", "running", "cancelling"):
            if time.monotonic() > deadline:
                raise TimeoutError(uid)
            time.sleep(.25)
            job = api(url, endpoint+"/"+uid)
        if job["status"] != "success":
            item["status"] = "failed"
            raise RuntimeError(job.get("error", job["status"]))
        item["seed"] = job["seed"]
    if req.get("kind") == "motion" and read(root/uid/"job.json")["description"] != path.read_text("utf8"):
        raise ValueError("动作与队列记录不一致")
    digest = check_output(path, req)
    if "kind" in req and read(root/uid/"job.json").get("sha256", digest) != digest:
        raise ValueError("任务产物已被替换")
    item.update(sha256=digest, status="success")
    save(root/"acceptance.json", report)


def execute(root, *, service=local_service, retry=None):
    with exclusive(root.parent/"p22-driver.lock"):
        # A worker can outlive a killed driver. Never recover while it still owns the queue.
        with exclusive(root.parent/"p22-worker.lock"):
            report = read(root/"acceptance.json")
        if report.get("status") not in ("planned", "running", "partial", "failed") or "batch" not in report:
            raise ValueError("批次只读")
        with exclusive(root/"driver.lock"):
            run_stages(root, report, service, retry)


def run_stages(root, report, service, retry):
    actions = inspect_run(root, report)
    if retry is not None:
        if retry not in report["config"]["select"] or actions["character"] != "keep":
            raise ValueError("请确认镜号并先恢复共用定妆")
        for key, action in actions.items():
            if action == "queued" and not key.startswith(f"{retry}."):
                raise ValueError("其他镜头仍在排队，请恢复整个批次")
    report["status"] = "running"
    save(root/"acceptance.json", report)
    key = "service"
    try:
        with service(root) as url:
            report["service"] = url
            for key, action in actions.items():
                if action == "keep":
                    continue
                if retry is not None and key != "export" and not key.startswith(f"{retry}."):
                    continue
                if action == "waiting":
                    action = inspect_stage(root, report, key, actions)
                if action == "waiting":
                    continue
                if action != "keep":
                    started = time.monotonic()
                    attempts = report["attempts"][key]
                    count = len(attempts)
                    try:
                        perform(url, root, report, key, action)
                    finally:
                        if len(attempts) > count:
                            attempts[-1]["elapsed_s"] = round(time.monotonic()-started, 6)
                actions[key] = "keep"
        final = inspect_run(root, report)
        if all(v == "keep" for v in final.values()):
            report["status"] = "complete"
        elif retry is not None:
            report["status"] = "partial"
        else:
            raise ValueError(f"批次完整性检查失败 {final}")
    except BaseException as exc:
        report["status"] = "failed"
        attempts = report["attempts"].get(key)
        if attempts and attempts[-1]["status"] == "running":
            attempts[-1]["status"] = "unverified"
        report["errors"].append(dict(stage=key, error=repr(exc), attempt=len(attempts or [])))
        raise
    finally:
        save(root/"acceptance.json", report)
        save(root/"performance.json", diagnose(root, report))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_mutually_exclusive_group(required=True)
    commands.add_argument("--config", type=Path)
    commands.add_argument("--status")
    commands.add_argument("--resume")
    parser.add_argument("--retry-shot", type=int)
    parser.add_argument("--plan-only", action="store_true")
    args = parser.parse_args()
    runs = BACKEND/"runs"
    if args.retry_shot is not None and not args.resume:
        parser.error("--retry-shot 需要 --resume")
    if args.plan_only and not args.config:
        parser.error("--plan-only 需要 --config")
    name = args.status or args.resume
    if name:
        if not re.fullmatch(r"p22-(custom-[a-f0-9]{32}|\d{8}-\d{6}-[a-f0-9]{6})", name):
            parser.error("无效的批次号")
        root = runs/name
        if root.resolve() != runs.resolve()/name:
            parser.error("批次目录无效")
    else:
        root = create(runs, read(args.config))
        print(root, flush=True)
    if not args.status and not args.plan_only:
        os.environ.update(TMP=str(root), TEMP=str(root), TMPDIR=str(root))
        sys.addaudithook(loopback_only)
        execute(root, retry=args.retry_shot)
    print(json.dumps(status(root), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
