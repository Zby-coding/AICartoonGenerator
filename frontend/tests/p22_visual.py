"""Build versioned human reviews and model comparisons without changing source runs."""
from datetime import datetime, timezone
from itertools import product
import threading

import av

from accept_media import inspect_source
from p22_catalog import Batch, RATIOS, checksum, evidence, read, review_dir
from manai.batch_lock import exclusive
from manai.local_images import Conflict
from manai.embedded_probe import board_story
from manai.h3_probe import video_prompt
from manai.pipeline import save

DIMENSIONS = ["角色一致性", "人体结构", "动作执行", "场景连续性", "画面稳定性"]
DEFECTS = ["严重变脸", "肢体畸形", "无故增加人物"]


def applicable(presence):
    return DIMENSIONS[2:] if presence == "none" else DIMENSIONS


def evaluate(presence, scores, comments, defects):
    names = applicable(presence)
    if (not isinstance(scores, dict) or not isinstance(comments, dict)
            or (scores.keys() | comments.keys()) - set(names)):
        raise ValueError("评价维度不适用")
    if any(type(v) is not int or not 1 <= v <= 5 for v in scores.values()):
        raise ValueError("评分必须为 1～5 的整数")
    if any(not isinstance(v, str) or len(v) > 2000 for v in comments.values()):
        raise ValueError("每条评语限 2000 字")
    if (not isinstance(defects, list) or any(v not in DEFECTS for v in defects)
            or len(set(defects)) != len(defects)):
        raise ValueError("严重缺陷选项无效")
    average = sum(scores.values())/len(names) if len(scores) == len(names) else None
    status = "pending"
    if defects:
        status = "fail"
    elif average is not None:
        status = "pass" if average >= 4 and min(scores.values()) >= 3 else "fail"
    return dict(scores=scores, comments=comments, defects=defects, status=status, average=average)


def compare_pair(wan, h3):
    fields = {"number":"镜号", "ratio":"画幅", "style":"画风", "story":"剧情",
              "prompt":"分镜", "cue":"出镜要求", "board_hash":"首帧", "motion":"动作"}
    reasons = [label+"不一致" for key, label in fields.items() if wan[key] != h3[key]]
    if wan["model"] != "wan" or h3["model"] != "h3" or wan["id"] == h3["id"]:
        reasons.append("模型或原片编号无效")
    for clip in (wan, h3):
        reasons.extend(clip.get("mismatches", []))
    return dict(wan=wan["id"], h3=h3["id"], valid=not reasons, reasons=list(dict.fromkeys(reasons)))


def parameters(folder, job, performance):
    path = folder/"report.json"
    worker = read(evidence(folder, path.name)) if path.exists() else {}
    settings = worker.get("settings", worker)
    sampling = worker.get("sampling_parameters", settings)
    sampler = sampling.get("sampler_name", sampling.get("sampler"))
    scheduler = sampling.get("scheduler")
    cfg = sampling.get("cfg")
    details = {"采样器":sampler, "调度器":scheduler, "步数":settings.get("steps"),
               "CFG":cfg, "宽":settings.get("width"), "高":settings.get("height"),
               "执行秒数":job.get("seconds"), "峰值显存 MiB":performance.get("peak_gpu_mib"),
               "系统最低可用 MiB":performance.get("min_available_mib"),
               "磁盘字节":performance.get("disk_bytes")}
    return details, worker


def keyframes(video, directory, uid):
    indices = (0, 30, 60, 90, 119)
    with av.open(str(video)) as movie:
        for i, frame in enumerate(movie.decode(video=0)):
            if i in indices:
                frame.to_image().save(directory/f"{uid}-{i}.png")
            if i == indices[-1]:
                break
    return [directory/f"{uid}-{i}.png" for i in indices if (directory/f"{uid}-{i}.png").is_file()]


class Review:
    def __init__(self, root):
        self.batch = Batch(root)
        self.directory = review_dir(self.batch.root)
        self.files = {}
        self.clips = {}
        self.lock = threading.Lock()
        performance = self.batch.root/"performance.json"
        self.performance = {item["id"]:item for item in
                            read(performance)["tasks"]} if performance.exists() else {}
        with exclusive(self.directory/"review.lock"):
            self.shots = list(self._shots())
            if not self.clips:
                raise ValueError("没有可复核的原片")
            self.history = self._history()
            self._publish()

    def _history(self):
        path = self.directory/"history.json"
        return read(path) if path.exists() else {}

    def _asset(self, path):
        url = "/assets/"+path.parent.name+"/"+path.name
        self.files[url] = path
        return url

    def _clip(self, item, number, ratio):
        batch = self.batch
        job = batch.take(item)
        uid, req = job["id"], job["request"]
        if uid in self.clips:
            raise ValueError("原片重复关联")
        board = batch.board(number, req["board"])["request"]
        first = evidence(batch.root, req["board"]+"/result.png")
        video = evidence(batch.root, uid+"/result.mp4")
        actual_hash = checksum(video)
        params, worker = parameters(video.parent, job, self.performance.get(uid, {}))
        cue = board.get("cue", {})
        presence = cue.get("presence", "actor")
        story = batch.config.get("story", board["prompt"])
        problems = []
        if board["ratio"] != ratio or board["style"] != batch.config.get("style", board["style"]):
            problems.append("与批次画幅或画风不符")
        if not batch.legacy:
            expected = batch.config["shots"][number-1]
            if (not board["prompt"].endswith(expected["prompt"])
                    or cue != expected.get("cue", cue)):
                problems.append("与配置剧情要求不符")
        if batch.studio:
            design = batch.data["shots"][str(number)]
            if design["board"] != req["board"]:
                problems.append("与工作台首帧不符")
            if design["motion"] != req["motion"]:
                problems.append("与工作台动作不符")
        if worker:
            settings = worker.get("settings", worker)
            if worker.get("status") != "success" or worker.get("model") != req["model"]:
                problems.append("未取得对应模型的成功推理报告")
            if settings.get("source_run") != req["board"]:
                problems.append("推理首帧来源不符")
            scene, cast = board_story(board)
            if req["model"] == "h3":
                expected_prompt = video_prompt(dict(story=scene, style=board["style"],
                                                    character=cast, motion=req["motion"]))
                if settings.get("prompt") != expected_prompt:
                    problems.append("H3 推理剧情或动作不符")
            elif (settings.get("story") != scene or settings.get("style") != board["style"]
                    or settings.get("motion") != req["motion"]):
                problems.append("Wan 推理剧情或动作不符")
        automatic = {"推理报告":worker.get("status", "缺失"), "SHA-256":item["sha256"]}
        frames = []
        try:
            if actual_hash != item["sha256"]:
                raise ValueError("原片校验值不符")
            media = inspect_source(video)
            frames = keyframes(video, self.directory, uid)
            automatic.update({"原片检查":"通过", "帧数":media["frames"], "帧率":media["fps"]})
        except (ValueError, OSError, av.error.FFmpegError) as exc:
            automatic.update({"原片检查":"未通过", "原因":str(exc)})
            problems.append("原片媒体检查未通过")
        clip = dict(id=uid, number=number, ratio=RATIOS[board["ratio"]], model=req["model"],
                    seed=str(job["seed"]), parameters=params, style=board["style"], story=story,
                    prompt=board["prompt"], cue=cue, presence=presence, motion=req["motion"],
                    board_hash=checksum(first), board=self._asset(first), video=self._asset(video),
                    frames=[self._asset(p) for p in frames], applicable=applicable(presence),
                    automatic=automatic, mismatches=problems)
        self.clips[uid] = clip
        return clip

    def _shots(self):
        for edition in self.batch.editions:
            for pos, number in enumerate(edition["numbers"]):
                clips = [self._clip(item, number, edition["ratio"])
                         for item in self.batch.versions(edition, pos)]
                if not clips:
                    continue
                wan = [c for c in clips if c["model"] == "wan"]
                h3 = [c for c in clips if c["model"] == "h3"]
                pairs = [compare_pair(a, b) for a, b in product(wan, h3)]
                common = {key: clips[0][key] for key in ("number", "ratio", "style", "story", "prompt", "presence")}
                yield dict(**common, clips=clips, pairs=pairs)

    def _latest(self, clip):
        entries = self.history.get(clip["id"], [])
        if entries:
            entry = entries[-1]
            if entry["sha256"] != clip["automatic"]["SHA-256"] or entry["board_hash"] != clip["board_hash"]:
                raise ValueError("历史评分对应的原片或首帧已变化")
            return entry
        return dict(revision=0, **evaluate(clip["presence"], {}, {}, []))

    def snapshot(self):
        with self.lock:
            self.history = self._history()
            shots = [dict(s, clips=[dict(c, review=self._latest(c)) for c in s["clips"]]) for s in self.shots]
            return dict(batch=self.batch.root.name, formal_pass=False, dimensions=DIMENSIONS, defects=DEFECTS,
                        shots=shots, legacy=self.batch.legacy)

    def _publish(self):
        save(self.directory/"automatic.json", {uid:c["automatic"] for uid,c in self.clips.items()})
        save(self.directory/"comparison.json", self.snapshot())

    def record(self, payload):
        if not isinstance(payload, dict) or set(payload) != {"id", "scores", "comments", "defects", "revision"}:
            raise ValueError("评价字段无效")
        uid = payload["id"]
        if not isinstance(uid, str) or uid not in self.clips or type(payload["revision"]) is not int:
            raise ValueError("原片或评价版本无效")
        clip = self.clips[uid]
        result = evaluate(clip["presence"], payload["scores"], payload["comments"], payload["defects"])
        with exclusive(self.directory/"review.lock"):
            with self.lock:
                self.history = self._history()
                if payload["revision"] != self._latest(clip)["revision"]:
                    raise Conflict("评价已更新，请重新读取后再保存")
                if (checksum(self.files[clip["video"]]) != clip["automatic"]["SHA-256"]
                        or checksum(self.files[clip["board"]]) != clip["board_hash"]):
                    raise ValueError("原片或首帧已变化，请重新复核")
                result.update(revision=payload["revision"]+1, saved_at=datetime.now(timezone.utc).isoformat(),
                              sha256=clip["automatic"]["SHA-256"], board_hash=clip["board_hash"])
                self.history.setdefault(uid, []).append(result)
                save(self.directory/"history.json", self.history)
            self._publish()
        return result
