"""Correlate saved queue jobs, worker reports, adopted takes and decoded video."""

import av
import numpy as np

from manai.local_images import SIZES, video_steps
from manai.local_video import canvas
from manai.media import check_png
from manai.metrics import checksum
from manai.pipeline import read


def check_take(directory, job, report, *, allow_draft=False):
    req = job["request"]
    model = req["model"]
    if req.get("profile") == "draft" and (not allow_draft or model != "wan"):
        raise ValueError("极速试片不能计入正式原片")
    steps = video_steps(req)
    if report.get("status") != "success" or report.get("model") != model:
        raise ValueError(f"{job['id']} 缺少成功推理报告，预检不算出片")
    if model == "h3":
        assert report["phase"] == "complete" and report["step"] == 20
        assert report["seed"] == job["seed"] and req["motion"] in report["prompt"]
        settings = record = report
        peak = report["after_decoding"]
    else:
        assert model == "wan"
        settings = report["settings"]
        record = report["stages"]["video"]
        assert record["status"] == "success" and "execution_success" in record["events"]
        assert record["sampling"] == {"step":steps, "total":steps}
        assert (settings["seed"] + 2) % 2**63 == job["seed"] and settings["motion"] == req["motion"]
        peak = record["after"]
    assert settings["source_run"] == req["board"] and settings["steps"] == steps
    size = canvas(directory.parent/req["board"], req.get("profile", model))
    media = record["media"]
    assert (media["width"], media["height"]) == size
    assert media["distinct_previews"] >= 3 and media["max_luma_difference"] >= .5
    with av.open(str(directory/"result.mp4")) as movie:
        track = movie.streams.video[0]
        assert not movie.streams.audio and track.codec_context.name == "h264"
        assert (track.width, track.height) == size and track.average_rate == 24
        assert track.duration * track.time_base == 5
        samples = []
        for i, frame in enumerate(movie.decode(video=0)):
            assert frame.pts * frame.time_base * 24 == i
            samples.append(frame.reformat(64, 36, format="gray", interpolation="AREA").to_ndarray())
        assert len(samples) == 120
        delta = np.abs(np.asarray(samples, dtype=np.int16) - samples[0]).mean(axis=(1, 2))
        assert delta.max() >= .5, f"{job['id']} 原片疑似静止"
    return dict(model=model, board=req["board"], motion=req["motion"], gpu=report["gpu"], media=media,
                peak_allocated_mib=peak["peak_allocated_mib"])


def verified_jobs(root):
    jobs = {}
    for path in sorted(root.glob("*/job.json")):
        directory = path.parent
        job = read(path)
        key, kind, req = job["id"], job["kind"], job["request"]
        assert key == directory.name == req["id"] and job["status"] == "success", key
        if not (directory/"report.json").is_file():
            raise ValueError(f"{key} 没有推理报告")
        report = read(directory/"report.json")
        item = dict(kind=kind, seed=job["seed"], seconds=job["seconds"])
        if kind == "video":
            file = directory/"result.mp4"
            item.update(check_take(directory, job, report))
        elif kind == "motion":
            file = directory/"motion.txt"
            text = file.read_text("utf8")
            assert report["phase"] == "draft" and text == job["description"] and len(text.splitlines()) == 3
            item.update(board=req["board"], description=text)
        else:
            file = directory/"result.png"
            stage = report["stages"][kind]
            assert stage["pid"] == job["pid"] and "execution_success" in stage["events"]
            assert stage["sampling"] == {"step":4, "total":4}
            check_png(file, *((640, 640) if kind == "character" else SIZES[req["ratio"]]))
            item.update(style=req["style"], gpu=job["gpu"])
            if kind == "board":
                item.update(reference=req["reference"], ratio=req["ratio"])
        jobs[key] = dict(item, sha256=checksum(file))
        if job.get("sha256", jobs[key]["sha256"]) != jobs[key]["sha256"]:
            raise ValueError(f"{key} 素材校验失败")
    return jobs


def verify(root, results):
    jobs = verified_jobs(root)
    assert len(jobs) == 14, "expected two characters, four boards, four drafts and four clips"
    assert [r["ratio"] for r in results] == [2, 1]
    for result in results:
        ratio = result["ratio"]
        shots = read(root/f"{ratio}-cut.json")["shots"]
        assert len(shots) == 2 and shots[0]["board"] != shots[1]["board"]
        assert jobs[shots[0]["board"]]["reference"] == jobs[shots[1]["board"]]["reference"]
        for index, shot in enumerate(shots):
            key = shot["board"]
            board = jobs[key]
            assert board["ratio"] == ratio and jobs[board["reference"]]["kind"] == "character"
            assert board["style"] == jobs[board["reference"]]["style"] == ("anime" if ratio == 2 else "film")
            related = [j for j in jobs.values() if j.get("board") == key]
            drafts = [j["description"] for j in related if j["kind"] == "motion"]
            assert len(drafts) == 1
            takes = [j for j in related if j["kind"] == "video"]
            expected = [["h3", "wan"], ["wan"]] if ratio == 2 else [["wan"], []]
            assert sorted(t["model"] for t in takes) == expected[index]
            assert all(take["motion"] == drafts[0].strip() for take in takes)
            if shot.get("clip"):
                assert jobs[shot["clip"]] in takes
    return jobs
