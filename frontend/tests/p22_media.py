"""Audit original clips and downloaded cuts independently of the production renderer."""
import argparse
import json
from uuid import uuid4

from accept_media import MediaError, check_pictures, inspect_export, inspect_source
from p22_catalog import Batch, batch_path, checksum, evidence, identifier, read, review_dir
from manai.pipeline import save


def legacy_adoptions(batch, ratio):
    state = read(evidence(batch.root, f"{ratio}.json"))
    library = next((item["value"] for origin in state["origins"] for item in origin["localStorage"]
                    if item["name"] == "manai.design.v1"), None)
    if not library:
        raise ValueError("缺少旧工作台采用记录")
    db = json.loads(library)
    project = db["list"][db["current"]]
    if project["ratio"] != ratio or len(project["shots"]) != 2:
        raise ValueError("旧工作台项目画幅或镜数不符")
    return [dict(board=s["job"]["id"], clip=s.get("cut", {}).get("selected")) for s in project["shots"]]


def adopted(batch, number):
    if batch.studio:
        record = batch.data["shots"][str(number)]
        version = batch.data["versions"][str(number)][-1]
        if type(version) is not int or not 1 <= version <= len(record["takes"]):
            raise ValueError("采用版本越界")
        return dict(board=record["board"], clip=record["takes"][version-1])
    item = batch.last(f"{number}.adopt")
    path = evidence(batch.root, identifier(item["id"])+".json")
    if checksum(path) != item["sha256"] or read(path) != item["request"]:
        raise ValueError("采用记录或校验值错误")
    return item["request"]


def compare(batch, edition, *, standard=True):
    numbers, cut = edition["numbers"], edition["cut"]
    legacy = legacy_adoptions(batch, edition["ratio"]) if batch.legacy else None
    preview = batch.data.get("preview")
    if cut["ratio"] != edition["ratio"] or len(cut["shots"]) != len(numbers):
        raise ValueError("导出画幅或镜数不符")
    if batch.studio and cut != batch.data["cut"]:
        raise ValueError("导出记录与下载请求不符")
    if preview is not None and len(preview) != len(numbers):
        raise ValueError("预览镜头数量不符")
    if not batch.legacy and (not numbers or len(set(numbers)) != len(numbers)
            or any(type(n) is not int or not 1 <= n <= len(batch.config["shots"]) for n in numbers)):
        raise ValueError("镜号范围或顺序错误")
    start = 0
    for pos, (number, shot) in enumerate(zip(numbers, cut["shots"])):
        try:
            selection = legacy[pos] if legacy else adopted(batch, number)
            clip = shot.get("clip")
            if (shot["board"], clip) != (selection["board"], selection.get("clip")):
                raise ValueError("采用版本与导出不符")
            if not batch.legacy and not batch.studio and selection != shot:
                raise ValueError("采用的剪辑参数与导出不符")
            if standard and batch.studio:
                if shot["seconds"] != 5 or shot.get("offset", 0) != 0 or not clip:
                    raise ValueError("标准版须从原片开头播放完整 5 秒")
                if shot["caption"] != batch.config["shots"][number-1].get("caption", ""):
                    raise ValueError("标准版字幕与剧本不符")
            if preview is not None:
                seen = preview[pos]
                if (seen["number"], seen.get("clip"), seen["caption"]) != (number, clip, shot["caption"]):
                    raise ValueError("预览顺序、采用版本或字幕与导出不符")
                if standard and batch.studio and not 5*pos <= seen["position"] < 5*(pos+1):
                    raise ValueError("预览时间不在对应镜头内")
            board = batch.board(number, shot["board"])
            if board["request"]["ratio"] != edition["ratio"]:
                raise ValueError("画幅与分镜不符")
            if clip is not None:
                versions = batch.versions(edition, pos)
                if not any(item["id"] == clip for item in versions):
                    raise ValueError("采用版本不属于本镜")
                identifier(clip)
            if type(shot["seconds"]) is not int or not 2 <= shot["seconds"] <= 10:
                raise ValueError("无效镜头时长")
            if (shot.get("tail", "hold") not in ("hold", "loop") or
                    not 0 <= shot.get("offset", 0) <= max(0, 5-shot["seconds"])):
                raise ValueError("无效入点或片尾处理")
        except (KeyError, IndexError, ValueError, TypeError) as exc:
            raise MediaError(str(exc), frame=start, shot=pos+1, number=number,
                             clip=shot.get("clip"), board=shot.get("board")) from exc
        start += shot["seconds"]*24


def failure(exc, **context):
    return {**context, **getattr(exc, "details", {"reason": str(exc)})}


def audit(root, *, standard=True):
    batch = Batch(root)
    strict = standard and not batch.legacy
    report = dict(batch=root.name, status="passed", standard=strict, formal_pass=False,
                  legacy=batch.legacy, sources=[], exports=[], errors=[])
    for edition in batch.editions:
        ratio, numbers = edition["ratio"], edition["numbers"]
        try:
            compare(batch, edition, standard=strict)
            for pos, n in enumerate(numbers):
                for item in batch.versions(edition, pos):
                    uid = item["id"]
                    try:
                        job = batch.take(item)
                        if job["request"]["board"] != edition["cut"]["shots"][pos]["board"]:
                            raise ValueError("原片首帧与本镜分镜不一致")
                        path = evidence(root, uid+"/result.mp4")
                        info = inspect_source(path)
                        if checksum(path) != item["sha256"]:
                            raise ValueError("原片校验值不符")
                        report["sources"].append(dict(number=n, id=uid, ratio=ratio,
                            model=job["request"]["model"], sha256=item["sha256"], **info))
                    except (ValueError, OSError, KeyError) as exc:
                        report["errors"].append(failure(exc, ratio=ratio, number=n, id=uid))
            path = evidence(root, edition["file"])
            shots = edition["cut"]["shots"]
            issues = []
            try:
                result = inspect_export(path, shots, ratio, standard=strict, issues=issues)
                error = check_pictures(path, shots, ratio, issues=issues)
            finally:
                for issue in issues:
                    idx = issue["shot"]-1
                    report["errors"].append(dict(issue, file=path.name, ratio=ratio, number=numbers[idx],
                                                 clip=shots[idx].get("clip")))
            if checksum(path) != edition["sha256"]:
                raise ValueError("成片校验值不符")
            timeline = [dict(shot, number=n, **{k:v for k,v in cap.items() if k != "caption"})
                        for n, shot, cap in zip(numbers, shots, result["captions"])]
            preview = "verified" if batch.data.get("preview") else "unavailable"
            report["exports"].append(dict(file=path.name, ratio=ratio, sha256=edition["sha256"],
                preview=preview, shots=timeline, max_picture_error=error, **result))
            if (strict or batch.legacy) and preview != "verified":
                report["status"] = "incomplete"
        except (ValueError, OSError, RuntimeError, KeyError, IndexError, TypeError) as exc:
            problem = failure(exc, file=edition["file"], ratio=ratio)
            pos = problem.get("shot")
            if pos and 1 <= pos <= len(numbers):
                problem["number"] = numbers[pos-1]
                problem["clip"] = edition["cut"]["shots"][pos-1].get("clip")
            report["errors"].append(problem)
    if report["errors"] or not report["exports"]:
        report["status"] = "failed"
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", required=True)
    parser.add_argument("--custom-length", action="store_true")
    args = parser.parse_args()
    root = batch_path(args.batch)
    destination = review_dir(root)/f"media-{uuid4().hex}.json"
    try:
        report = audit(root, standard=not args.custom_length)
    except (KeyError, ValueError, OSError, TypeError, IndexError) as exc:
        report = dict(batch=root.name, status="failed", formal_pass=False, errors=[failure(exc)])
    save(destination, report)
    print(report["status"], destination, report["errors"], flush=True)
    raise SystemExit(0 if report["status"] == "passed" else 1)
