"""Correlate a studio episode or excerpt with its local GPU evidence."""
import argparse
import math
import re
from pathlib import Path
from uuid import uuid4

import av

from p22_catalog import BACKEND, Batch, batch_path, checksum, evidence, load_job, read, review_dir, studio_project
from p22_evidence import check_take
from p22_performance import diagnose
from p22_visual import Review
from manai.pipeline import save
from manai.local_images import SIZES
from manai.media import check_png

PRODUCTIONS = {
    "A01": ("film", "16:9", [1,2,3,4,5,6], [2,5]),
    "A02": ("anime", "16:9", [1,2,3,4,5,6], [2,5]),
    "A03": ("film", "9:16", [4,5], [5]),
    "A04": ("anime", "1:1", [2,3], [2]),
}
SPEC_PATH = BACKEND.parent/"asset/docs/04-规格与任务/P2.2-SPEC.md"


def check_profile(spec, config):
    section = spec.partition("### 4.3")[2].partition("### 4.4")[0]
    profile = dict(re.findall(r"^\| ([^|]+?) \| ([^|]+?) \|$", section, re.MULTILINE))
    role, _, description = "".join(config["character"].split()).partition("，")
    traits = re.split(r"[，、]|(?=[男女]性)", profile["外貌"]+"，"+profile["服装"])
    if (role != profile["姓名"] or profile["身份"] not in description
            or re.findall(r"\d+岁", description) != [profile["年龄"].replace(" ", "")]
            or any(trait not in description for trait in traits)):
        raise ValueError("角色姓名、年龄、身份、外貌或服装与定稿不符")

    # The cue can specify the fuel and shape, but all three shots must use the same description.
    prop = profile["核心道具"]
    descriptions = {s["cue"]["prop"] for s in config["shots"][2:5]}
    if len(descriptions) != 1 or prop not in next(iter(descriptions)).replace("油灯", "灯"):
        raise ValueError("第 03～05 镜核心道具缺失或描述不一致")


def check_plan(batch, config, production):
    if not batch.root.name.startswith("p22-studio-") or batch.legacy or not batch.studio:
        raise ValueError(f"{production} 仅接受本批生产工作台任务")
    if config != batch.config:
        raise ValueError("工作台批次与指定的原始输入不符")
    style, ratio, numbers, comparisons = PRODUCTIONS[production]
    if (config["style"] != style or config["ratio"] != ratio or config["model"] != "wan"
            or config["select"] != numbers or sorted(config["compare"]) != comparisons
            or len(config["shots"]) != 6 or any(s.get("model", "wan") != "wan" for s in config["shots"])):
        raise ValueError(f"与 {production} 画风、画幅和对照镜头矩阵不符")
    # Read the agreed synopsis from the frozen specification, never from a bundled input file.
    spec = SPEC_PATH.read_text("utf8")
    synopsis = spec.partition("### 4.2 故事概要")[2].partition("### 4.3")[0].strip()
    if (not synopsis or "".join(config["story"].split()) != "".join(synopsis.split())
            or not config["title"] or f"- 名称：《{config['title']}》" not in spec
            or config["framing"] != ["远景", "近景", "特写", "中景", "近景", "远景"]
            or [s["cue"]["presence"] for s in config["shots"]] != ["none","actor","hands","back","actor","none"]):
        raise ValueError("剧本、景别或出镜顺序与定稿不符")
    check_profile(spec, config)
    first, *rest = batch.data["submissions"]
    if (first["mode"] != "episode" or first["model"] != "wan" or first["shots"] != numbers
            or any(group["model"] != "h3" for group in rest)
            or sorted(n for group in rest for n in group["shots"]) != comparisons):
        raise ValueError("需要一次整集 Wan 提交并补充指定的 H3 对照")


def check_queue(batch, queue):
    attempts = batch.data["attempts"]
    expected = [item["id"] for key, items in attempts.items() if key != "export" for item in items]
    if (len(expected) != len(set(expected)) or
            set(expected) != {p.parent.name for p in batch.root.glob("*/job.json")}):
        raise ValueError("存在重复、缺失或未关联的任务")
    numbers, comparisons = batch.config["select"], batch.config["compare"]
    for pos, number in enumerate(numbers):
        items = batch.versions(batch.editions[0], pos)
        models = ["wan", "h3"] if number in comparisons else ["wan"]
        if [item["request"]["model"] for item in items] != models:
            raise ValueError(f"{number} 原片重复、缺失或模型不符")
        for item in items:
            job = batch.take(item)
            if "profile" in job["request"]:
                raise ValueError(f"{number} 试片不能计入正式原片")
            source = batch.data["shots"][str(number)]
            if job["request"]["board"] != source["board"] or job["request"]["motion"] != source["motion"]:
                raise ValueError(f"{number} 原片与本镜首帧或动作不符")
            created, waited, duration = job["created"], job["performance"]["queue_s"], job["seconds"]
            if not (all(map(math.isfinite, (created, waited, duration))) and waited >= 0 and duration > 0):
                raise ValueError(f"{job['id']} 任务计时无效")
            queue.append(dict(id=job["id"], number=number, model=job["request"]["model"], pid=job["pid"],
                              created=created, started=created+waited, ended=created+waited+duration))
    # The studio submits the first group concurrently. Arrival order can differ from shot order.
    queue.sort(key=lambda r: r["started"])
    first = queue[:len(numbers)]
    if ([r["model"] for r in queue] != ["wan"]*len(numbers)+["h3"]*len(comparisons)
            or len({r["pid"] for r in first}) != 1 or max(r["created"] for r in first) >= queue[0]["ended"]):
        raise ValueError("未在同一服务连续生成整集 Wan 后再生成 H3")
    boundaries = set()
    for recovery in batch.data.get("recoveries", []):
        name = recovery["file"]
        if not re.fullmatch(r"interrupted-[a-f0-9]{32}\.json", name):
            raise ValueError("恢复记录路径无效")
        prior = read(evidence(batch.root, name))
        groups = prior["submissions"]
        if (prior["batch"] != batch.root.name or prior["config"] != batch.config
                or prior["status"] not in ("failed", "running") or prior["errors"] != recovery["errors"]
                or groups != batch.data["submissions"][:len(groups)]):
            raise ValueError("恢复记录与原批次、诊断或提交顺序不符")
        boundaries.add(sum(len(group["shots"]) for group in groups))
    for index, (prev, curr) in enumerate(zip(queue, queue[1:]), 1):
        # Job durations are rounded to milliseconds by the queue.
        if curr["started"] < prev["ended"] - .001:
            raise ValueError(f"推理时间重叠 {prev['id']} / {curr['id']}")
        if curr["pid"] != prev["pid"] and index not in boundaries:
            raise ValueError("视频服务变更缺少对应的批次恢复记录")


def check_style_switches(batch, project):
    style = batch.config["style"]
    alternate = "film" if style == "anime" else "anime"
    shared = ("engine", "ratio", "title", "idea", "role", "look")
    for phase in ("design", "adopted"):
        before = read(evidence(batch.root, f"{style}-{phase}.json"))
        other = read(evidence(batch.root, f"{alternate}-{phase}.json"))
        restored = studio_project(read(evidence(batch.root, f"{phase}-state.json")))
        for snapshot in (before, other, restored):
            if (any(snapshot[k] != project[k] for k in shared)
                    or len(snapshot["shots"]) != len(project["shots"])):
                raise ValueError(f"{phase} 切换画风时剧情、角色或镜数改变")
        if (before["type"] != project["type"] or restored["type"] != project["type"]
                or other["type"] != 1-project["type"] or other.get("character")
                or any(s.get("otherCharacter") for s in (before, restored, project))
                or other.get("otherCharacter") != project["character"]
                or before["character"] != project["character"] or restored["character"] != project["character"]):
            raise ValueError(f"{phase} 画风切换或定妆照隔离异常")
        for i, shot in enumerate(project["shots"]):
            # The design snapshot predates video generation. Only the confirmed motion exists.
            original = before["shots"][i]
            switched = other["shots"][i]
            cut = shot["cut"] if phase == "adopted" else {"motion": shot["cut"]["motion"]}
            if (original != dict(shot, cut=cut) or restored["shots"][i] != original
                    or original.get("otherJob") or original.get("otherCut")
                    or any(switched.get(k) != shot.get(k) for k in ("seconds", "scale", "cue", "prompt", "caption"))
                    or switched.get("job") or switched.get("cut")
                    or switched.get("otherJob") != shot["job"] or switched.get("otherCut") != cut):
                raise ValueError(f"{phase} 第 {batch.config['select'][i]} 镜切换画风后出镜清单、分镜或版本不符")


def check_adoptions(batch):
    data, config = batch.data, batch.config
    numbers = config["select"]
    baseline = [data["shots"][str(n)]["takes"][0] for n in numbers]
    expected = []
    for pos, n in enumerate(numbers):
        if n not in config["compare"]:
            continue
        for version in (2, 1):
            selected = baseline.copy()
            selected[pos] = data["shots"][str(n)]["takes"][version-1]
            expected.append(dict(number=n, version=version, selected=selected))
    if data["adoptions"] != expected:
        raise ValueError("切换、回退未完成或误改其他镜头")

    project = studio_project(read(evidence(batch.root, "adopted.json")))
    if (project["engine"] != 2 or project["type"] != int(config["style"] == "anime")
            or project["ratio"] != batch.editions[0]["ratio"] or len(project["shots"]) != len(numbers)
            or project["idea"] != config["story"] or project["title"] != config["title"]
            or project["role"]+"，"+project["look"] != config["character"]):
        raise ValueError("工作台项目与指定剧本或角色不符")
    for n, shot, current in zip(numbers, project["shots"], baseline):
        source = config["shots"][n-1]
        record = data["shots"][str(n)]
        cut = shot["cut"]
        if (shot["seconds"] != 5 or shot["scale"] != config["framing"][n-1] or shot["cue"] != source["cue"]
                or shot["prompt"] != source["prompt"] or shot["job"]["id"] != record["board"]
                or cut["motion"].strip() != record["motion"]):
            raise ValueError(f"{n} 镜头设定、首帧或动作与快照不符")
        if (data["versions"][str(n)] != ([1,2,1] if n in config["compare"] else [1])
                or cut["selected"] != current or [t["id"] for t in cut["takes"]] != record["takes"]
                or any(t["board"] != record["board"] or t["motion"] != record["motion"]
                       or t["version"] != v or t["model"] != ("wan" if v == 1 else "h3")
                       for v, t in enumerate(cut["takes"], 1))):
            raise ValueError(f"{n} 回退后原版本丢失或采用版本错误")
    # Both models have completed before adoption. Only cut.selected may change.
    identity = ("engine", "type", "ratio", "idea", "title", "role", "look", "character")
    for change in expected:
        name = f"adopt-{change['number']}-v{change['version']}.json"
        snapshot = studio_project(read(evidence(batch.root, name)))
        if snapshot.get("otherCharacter") or any(snapshot.get(k) != project[k] for k in identity):
            raise ValueError(f"{name} 项目或定妆照改变")
        if len(snapshot["shots"]) != len(numbers):
            raise ValueError(f"{name} 镜头数量改变")
        for n, original, selected, actual in zip(numbers, project["shots"], change["selected"], snapshot["shots"], strict=True):
            if actual != dict(original, cut=dict(original["cut"], selected=selected)):
                raise ValueError(f"{name} 第 {n} 镜采用版本、原片清单或镜头设定改变")
    check_style_switches(batch, project)
    return project["character"]["id"]


def check_design_asset(root, job, ratio):
    uid, kind = job["id"], job["kind"]
    worker = read(evidence(root, uid+"/report.json"))
    filename = uid+("/motion.txt" if kind == "motion" else "/result.png")
    path = evidence(root, filename)
    if checksum(path) != job["sha256"]:
        raise ValueError(f"{uid} 素材校验值不符")
    if kind == "motion":
        if worker["phase"] != "draft" or path.read_text("utf8") != job["description"]:
            raise ValueError(f"{uid} 动作草稿来源不符")
    else:
        stage = worker["stages"][kind]
        if (stage["pid"] != job["pid"] or "execution_success" not in stage["events"]
                or stage["sampling"] != dict(step=4, total=4) or not job["gpu"]):
            raise ValueError(f"{uid} 缺少真实采样证据")
        check_png(path, *((640,640) if kind == "character" else SIZES[ratio]))
    return filename


def check_design(batch, portrait):
    config = batch.config
    ratio = batch.editions[0]["ratio"]

    def verify(key, kind):
        item = batch.last(key)
        uid = item["id"]
        job = load_job(batch.root, uid, kind)
        filename = check_design_asset(batch.root, job, ratio)
        if (item["request"] != job["request"] or item["file"] != filename
                or item["sha256"] != job["sha256"]):
            raise ValueError(f"{key} 原始记录或文件不符")
        return job

    role = verify("character", "character")["request"]
    if role["id"] != portrait or role["style"] != config["style"] or role["character"] != config["character"]:
        raise ValueError("定妆照与工作台不符")
    for n in config["select"]:
        shot = batch.data["shots"][str(n)]
        board = verify(f"{n}.board", "board")["request"]
        expected = config["shots"][n-1]
        needs_actor = expected["cue"]["presence"] in ("actor", "back")
        if (board["id"] != shot["board"] or board["ratio"] != ratio or board["style"] != config["style"]
                or board["character"] != config["character"] or board["cue"] != expected["cue"]
                or board.get("reference") != (portrait if needs_actor else None)
                or not board["prompt"].startswith(config["framing"][n-1]+"，")
                or not board["prompt"].endswith("。"+expected["prompt"])):
            raise ValueError(f"{n} 分镜任务、定妆照或剧情不符")
        if n in (4, 5):
            reference = batch.data["shots"]["3"]["board"] if 3 in config["select"] else None
            if board.get("visual") != reference:
                raise ValueError(f"{n} 道具参考与本批第 03 镜分镜不符")
        job = verify(f"{n}.motion", "motion")
        draft = job["description"].strip()
        if (job["request"]["board"] != shot["board"] or job["request"]["seconds"] != 5
                or len(draft.splitlines()) != 3 or shot["draft"] != draft
                or shot["motion"] != config.get("edits", {}).get(str(n), draft).strip()):
            raise ValueError(f"{n} 动作草稿或确认动作不符")


def check_performance(batch, performance):
    # diagnose measures individual task folders and the export, never the batch or review directory.
    for items in batch.data["attempts"].values():
        for item in items:
            evidence(batch.root, item["file"])
            if item["request"].get("kind") == "video" and item["file"] != item["id"]+"/result.mp4":
                raise ValueError("视频任务输出不在本任务目录")
    if performance != diagnose(batch.root, batch.data):
        raise ValueError("性能、资源或诊断记录与任务不符")
    if (any(performance["incidents"].values()) or performance["unassociated"] or performance["errors"]
            or any(row["error"] or row["status"] != "success" for row in performance["tasks"])):
        raise ValueError("存在异常中断、失败、重复、显存溢出或素材损坏，详见 performance.json")
    rows = [row for row in performance["tasks"] if row["stage"] == "video"]
    if len(rows) != len(batch.config["select"]) + len(batch.config["compare"]):
        raise ValueError("视频任务数量与生产矩阵不符")
    for row in rows:
        if (not row["peak_gpu_mib"] or row["min_available_mib"] is None or not row["disk_bytes"]
                or row["retry"] or row["over_target"] and not row["analysis"]):
            raise ValueError(f"{row['id']} 性能指标、重试或超时诊断异常")


def check_video(batch, entry):
    uid = entry["id"]
    job = load_job(batch.root, uid, "video")
    worker = read(evidence(batch.root, uid+"/report.json"))
    if worker.get("status") != "success":
        raise ValueError(f"{uid} 未取得成功推理报告，预检不能算作原片")
    wan = entry["model"] == "wan"
    params = worker.get("sampling_parameters", {}) if wan else worker
    if (not params.get("sampler_name" if wan else "sampler") or not params.get("scheduler")
            or params.get("steps") != 20 or wan and (params.get("cfg") is None or params.get("denoise") is None)):
        raise ValueError(f"{uid} 采样参数不完整")
    if not __debug__:
        raise ValueError("推理检查要求启用 Python 断言")
    try:
        info = check_take(batch.root/uid, job, worker)
    except AssertionError as exc:
        raise ValueError(f"{uid} 采样、源帧、种子、视频格式或实际运动不符 {exc}") from exc

    media = info["media"]
    if (not info["gpu"] or (media["seconds"], media["fps"], media["frames"]) != (5,24,120)
            or type(job["seed"]) is not int or job["seed"] < 0):
        raise ValueError(f"{uid} 设备、媒体或种子证据不符")
    return dict(id=uid, number=entry["number"], sha256=job["sha256"], seed=job["seed"],
                report=uid+"/report.json", report_sha256=checksum(batch.root/uid/"report.json"),
                file=uid+"/result.mp4", **info)


def check_comparisons(batch, takes):
    review = Review(batch.root)
    pairs = [pair for shot in review.shots for pair in shot["pairs"]]
    if len(pairs) != len(batch.config["compare"]) or not all(pair["valid"] for pair in pairs):
        raise ValueError(f"双模型对照不符 {pairs}")
    for take in takes:
        clip = review.clips[take["id"]]
        if (clip["mismatches"] or len(clip["frames"]) != 5 or take["sha256"] != clip["automatic"]["SHA-256"]):
            raise ValueError(f"{take['id']} 原片、关键帧或推理条件不符 {clip['mismatches']}")
        take.update(board_hash=clip["board_hash"], parameters=clip["parameters"],
                    keyframes=[review.files[url].name for url in clip["frames"]])
    return pairs


def audit_production(root, config, *, production="A01"):
    report = dict(batch=root.name, production=production, status="failed", formal_pass=False,
                  counts=dict(wan=0, h3=0), queue=[], errors=[])
    try:
        if (root/"performance.json").is_file():
            report["performance"] = read(evidence(root.resolve(), "performance.json"))
        batch = Batch(root)
        report["recoveries"] = batch.data.get("recoveries", [])
        report["recovery_review_required"] = bool(report["recoveries"])
        check_plan(batch, config, production)
        check_queue(batch, report["queue"])
        report["character"] = check_adoptions(batch)
        check_design(batch, report["character"])
        check_performance(batch, report["performance"])
        takes = [check_video(batch, entry) for entry in report["queue"]]
        if len({take["sha256"] for take in takes}) != len(takes):
            raise ValueError("多条原片复用相同文件")
        report["pairs"] = check_comparisons(batch, takes)
        report.update(status="passed", takes=takes, adoptions=batch.data["adoptions"],
                      counts={model:sum(t["model"] == model for t in takes) for model in ("wan", "h3")})
    except KeyError as exc:
        report["errors"].append(f"缺少必需证据 {exc}")
    except (IndexError, TypeError, ValueError, OSError, AttributeError, av.error.FFmpegError) as exc:
        report["errors"].append(str(exc))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--production", choices=PRODUCTIONS, default="A01")
    args = parser.parse_args()
    root = batch_path(args.batch)
    result = audit_production(root, read(args.config), production=args.production)
    destination = review_dir(root)/f"production-{uuid4().hex}.json"
    save(destination, result)
    print(result["status"], destination, result["counts"], result["errors"], flush=True)
    raise SystemExit(0 if result["status"] == "passed" else 1)
