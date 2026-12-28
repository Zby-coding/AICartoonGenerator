"""Parameterised P2.2 production studio driver. Never grants formal acceptance."""
import argparse
from collections import defaultdict
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import time
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from accept_media import inspect_source
from p22 import button, wait_for, inspect_export
from local_gpu import LOCAL_CHROME
from p22_batch import BACKEND, RATIOS, checksum, exclusive, local_worker, loopback_only, output_file, plan, read, save
from p22_performance import diagnose
from p22_catalog import evidence, identifier, load_job, studio_project


def validate(config):
    base = dict(config)
    title = base.pop("title", "新项目")
    framing = base.pop("framing", None)
    edits = base.pop("edits", {})
    compare = base.pop("compare", [])
    plan(base)
    if not isinstance(title, str) or not title.strip() or len(title) > 36:
        raise ValueError("title 需要 1～36 字")
    if "framing" in config and (not isinstance(framing, list) or len(framing) != len(base["shots"])
            or any(s not in ("远景", "全景", "中景", "近景", "特写") for s in framing)):
        raise ValueError("framing 需要逐镜填写有效景别")
    ids = base["select"]
    if (not isinstance(edits, dict) or any(k not in map(str, ids) or not isinstance(v, str)
            or not v.strip() or len(v) > 1200 for k, v in edits.items())):
        raise ValueError("edits 需要已选镜号及有效动作")
    if (not isinstance(compare, list) or any(type(i) is not int or i not in ids for i in compare)
            or len(set(compare)) != len(compare)):
        raise ValueError("compare 需要不同的已选镜号")
    if len(config["story"]) > 20000 or len(config["character"]) > 500:
        raise ValueError("超出工作台剧本或角色长度")
    if any(len(s["prompt"]) > 500 for s in config["shots"]):
        raise ValueError("工作台画面描述最长 500 字")


def role_fields(config):
    role, _, look = config["character"].partition("，")
    if len(role)>20 or not role.strip():
        role, look = "主角", config["character"]
    return role.strip(), look.strip()


def compose(page, root, report, wait):
    config = report["config"]
    ids = config["select"]
    page.get_by_label("生成方式").select_option("2")
    page.get_by_label("画面比例").select_option(str(RATIOS.index(config["ratio"])))
    page.get_by_label("创作类型").select_option("1" if config["style"] == "anime" else "0")
    page.get_by_label("故事或剧本").fill(config["story"])
    button(page.locator("#compose"), "开始创作").click()
    page.get_by_label("项目名称").fill(config.get("title", root.name[-16:]))
    page.get_by_label("镜头数量").fill(str(len(ids)))
    button(page, "确认剧本并拆分").click()
    role, look = role_fields(config)
    page.get_by_label("角色名", exact=True).fill(role)
    page.get_by_label("外貌与性格").fill(look)
    for pos, number in enumerate(ids, 1):
        prefix = f"第 {pos} 镜"
        shot = config["shots"][number-1]
        page.get_by_label(prefix+"画面描述").fill(shot["prompt"])
        if "cue" in shot:
            cue = shot["cue"]
            page.get_by_label(prefix+"出镜方式").select_option(cue["presence"])
            page.get_by_label(prefix+"场景").fill(cue["scene"])
            page.get_by_label(prefix+"道具").fill(cue["prop"])
    page.screenshot(path=root/"design.png", full_page=True)
    button(page, "确认整套设定并定妆").click()
    wait(button(page, "批量生成").is_visible, 1200)
    report["original_seconds"] = []
    for pos, number in enumerate(ids):
        page.locator(".takes .take").nth(pos).click()
        duration = page.get_by_label("时长")
        expect(duration).to_have_value("4")
        report["original_seconds"].append(int(duration.input_value()))
        duration.select_option("5")
        if "framing" in config:
            page.get_by_label("景别").select_option(config["framing"][number-1])
        page.get_by_label("台词 / 旁白").fill(config["shots"][number-1].get("caption", ""))
    minutes, seconds = divmod(5*len(ids), 60)
    expect(page.locator("#summary")).to_contain_text(f"{minutes:02}:{seconds:02}")
    page.screenshot(path=root/"framing.png", full_page=True)
    save(root/"framing.json", page.context.storage_state())
    with page.expect_request("**/api/images"):
        button(page, "批量生成").click()
    # The workbench persists all IDs, including shots waiting for visual references.
    handles = page.wait_for_function("""count => {
        const db = JSON.parse(localStorage.getItem('manai.design.v1'))
        const ids = db?.list[db.current]?.shots.map(s=>s.job?.id)
        return ids?.length===count && ids.every(Boolean) ? ids : false
    }""", arg=len(ids))
    for n, uid in zip(ids, handles.json_value()):
        report["shots"][str(n)] = dict(board=uid)
    save(root/"acceptance.json", report)
    wait(page.get_by_text(f"已完成 {len(ids)} / {len(ids)}", exact=True).is_visible, 900*len(ids))
    page.screenshot(path=root/"boards.png", full_page=True)
    button(page, "生成动态视频").click()
    field = page.get_by_label("动作与运镜")
    wait(lambda: field.is_visible() and page.locator(".motion-queue").count() == 0
             and bool(field.input_value().strip()), 600*len(ids))


def select_shot(page, config, number):
    page.locator(".motion-shots button").nth(config["select"].index(number)).click()


def motions(page, root, report):
    config = report["config"]
    for number in config["select"]:
        select_shot(page, config, number)
        board = page.locator(".is-current img").get_attribute("src").split("/")[-2]
        req = read(root/board/"job.json")["request"]
        shot = config["shots"][number-1]
        if board != report["shots"][str(number)]["board"]:
            raise ValueError(f"{number} 首帧来源不符")
        if (req["ratio"] != RATIOS.index(config["ratio"]) or req["style"] != config["style"]
                or not req["prompt"].endswith(shot["prompt"]) or req["cue"] != shot.get("cue", req["cue"])):
            raise ValueError(f"{number} 分镜参数不符")
        field = page.get_by_label("动作与运镜")
        draft = field.input_value().strip()
        if not draft:
            raise ValueError(f"{number} 缺少 AI 动作")
        edited = config.get("edits", {}).get(str(number), draft).strip()
        if edited != draft:
            field.fill(edited)
        report["shots"][str(number)] = dict(board=board, draft=draft, motion=edited, takes=[])
    page.screenshot(path=root/"motion.png", full_page=True)


def project(page):
    return page.evaluate("""() => {
        const db = JSON.parse(localStorage.getItem('manai.design.v1'))
        return db.list[db.current]
    }""")


def verify_styles(page, root, report, phase):
    config = report["config"]
    style = config["style"]
    other = "anime" if style == "film" else "film"
    labels = {"anime": "动漫漫剧", "film": "真人短剧"}
    page.reload()
    for n in config["select"]:
        select_shot(page, config, n)
        expect(page.get_by_label("动作与运镜")).to_have_value(report["shots"][str(n)]["motion"])
    button(page, "角色设定").click()
    original = project(page)
    save(root/f"{style}-{phase}.json", original)
    button(page, labels[other]).click()
    page.reload()
    expect(button(page, labels[other])).to_have_attribute("aria-pressed", "true")
    alternate = project(page)
    save(root/f"{other}-{phase}.json", alternate)
    page.screenshot(path=root/f"{other}-{phase}.png", full_page=True)
    if (original["idea"] != config["story"] or original["idea"] != alternate["idea"]
            or original["type"] != int(style == "anime") or alternate["type"] == original["type"]
            or original["character"] != alternate.get("otherCharacter") or alternate.get("character")
            or len(original["shots"]) != len(config["select"]) or len(alternate["shots"]) != len(original["shots"])):
        raise ValueError("两版剧情或定妆照不符")
    for i, n in enumerate(config["select"]):
        before, after = original["shots"][i], alternate["shots"][i]
        shot = config["shots"][n-1]
        if (before["seconds"] != 5 or before["prompt"] != shot["prompt"]
                or ("framing" in config and before["scale"] != config["framing"][n-1])
                or ("cue" in shot and before.get("cue") != shot["cue"])
                or any(before.get(k) != after.get(k) for k in ("seconds","scale","cue","prompt","caption"))
                or after.get("job") or after.get("cut")
                or after.get("otherJob") != before["job"] or after.get("otherCut") != before["cut"]):
            raise ValueError(f"{n} 分镜设定或画风隔离异常")
    button(page, labels[style]).click()
    expect(button(page, labels[style])).to_have_attribute("aria-pressed", "true")
    restored = project(page)
    if restored["character"] != original["character"] or restored["shots"] != original["shots"]:
        raise ValueError("切回原画风后素材或采用版本改变")
    button(page, "动态视频").click()
    expect(page.get_by_label("动作与运镜")).to_be_visible()
    save(root/f"{phase}-state.json", page.context.storage_state())


def submit(page, root, report, numbers, model, mode, wait):
    config = report["config"]
    shots = report["shots"]
    button(page, "快速" if model == "wan" else "高质量").click()
    if mode == "episode":
        label = f"生成整集 · {len(numbers)} 镜"
    elif mode == "single":
        select_shot(page, config, numbers[0])
        label = "重做本镜视频" if shots[str(numbers[0])]["takes"] else "生成本镜视频"
    else:
        for n in numbers:
            index = config["select"].index(n)+1
            page.get_by_label(f"选择镜头 {index:02}").check()
        label = f"生成选中镜头 ({len(numbers)})"
    report["submissions"].append(dict(mode=mode, model=model, shots=numbers))
    with page.expect_request("**/api/videos"):
        button(page, label).click()
    save(root/f"submitted-{len(report['submissions'])}.json", page.context.storage_state())
    save(root/"acceptance.json", report)
    finish_group(page, root, report, wait)


def finish_group(page, root, report, wait):
    group = report["submissions"][-1]
    numbers, model = group["shots"], group["model"]
    wait(lambda: page.locator(".motion-queue").count() == 0, 10800*len(numbers))
    resolved = {}
    for n in numbers:
        select_shot(page, report["config"], n)
        shot = report["shots"][str(n)]
        if page.get_by_role("alert").count():
            raise RuntimeError(page.get_by_role("alert").all_inner_texts())
        links = page.locator(".version-list a")
        expect(links).to_have_count(len(shot["takes"])+1)
        uid = links.first.get_attribute("href").split("/")[-2]
        job = read(root/uid/"job.json")
        expected = dict(kind="video", id=uid, board=shot["board"], motion=shot["motion"], model=model)
        if job["status"] != "success" or job["request"] != expected:
            raise ValueError(f"{n} 视频任务与编辑后的动作、模型或首帧不符")
        resolved[str(n)] = uid
    for key, uid in resolved.items():
        report["shots"][key]["takes"].append(uid)
        report["versions"][key] = [1]
    save(root/f"completed-{len(report['submissions'])}.json", page.context.storage_state())
    save(root/"acceptance.json", report)


def video_groups(config):
    groups = defaultdict(list)
    comparisons = defaultdict(list)
    for n in config["select"]:
        model = config["shots"][n-1].get("model", config["model"])
        groups[model].append(n)
        if n in config.get("compare", []):
            comparisons["wan" if model == "h3" else "h3"].append(n)
    plan = []
    for model, numbers in groups.items():
        mode = "single" if len(numbers)==1 else "episode" if len(groups)==1 else "multi"
        plan.append(dict(shots=numbers, model=model, mode=mode))
    for model, numbers in comparisons.items():
        plan.append(dict(shots=numbers[:1], model=model, mode="single"))
        if len(numbers)>1:
            plan.append(dict(shots=numbers[1:], model=model, mode="multi" if len(numbers)>2 else "single"))
    return plan, comparisons


def generate(page, root, report, wait):
    config = report["config"]
    groups, comparisons = video_groups(config)
    if report["submissions"] and not (root/f"completed-{len(report['submissions'])}.json").exists():
        finish_group(page, root, report, wait)
    for group in groups[len(report["submissions"]):]:
        submit(page, root, report, group["shots"], group["model"], group["mode"], wait)
    for numbers in comparisons.values():
        for n in numbers:
            select_shot(page, config, n)
            expect(page.locator(".motion-tag")).to_have_text("已采用 V1")
            button(page, "对比").click()
            button(page, "同步重播").click()
            page.wait_for_function("""() => {
                const pair = [...document.querySelectorAll('.compare-pair video')]
                return pair.length===2 && pair.every(v=>v.currentTime>.1)
            }""")
            page.screenshot(path=root/f"compare-{n}.png", full_page=True)
            button(page, "全部暂停").click()
            for version in (2, 1):
                button(page, f"采用 V{version}").click()
                expect(page.locator(".motion-tag")).to_have_text(f"已采用 V{version}")
                report["versions"][str(n)].append(version)
                selected = [s["cut"].get("selected") for s in project(page)["shots"]]
                expected = [report["shots"][str(i)]["takes"][version-1 if i == n else 0]
                            for i in config["select"]]
                if selected != expected:
                    raise ValueError(f"{n} 采用 V{version} 时出现镜头串版")
                report.setdefault("adoptions", []).append(dict(number=n, version=version, selected=selected))
                save(root/"acceptance.json", report)
                save(root/f"adopt-{n}-v{version}.json", page.context.storage_state())
    save(root/"adopted.json", page.context.storage_state())


def download_cut(page, path):
    button(page, "导出 MP4").click()
    with page.expect_request("**/api/export") as request, page.expect_download(timeout=600000) as download:
        button(page, "开始合成").click()
    download.value.save_as(path)
    return request.value.post_data_json


def export(page, root, report):
    config = report["config"]
    ids = config["select"]
    button(page, "进入时间线").click()
    for pos, n in enumerate(ids, 1):
        button(page, f"编辑镜头 {pos:02}").click()
        page.get_by_label("入片时长").select_option("5")
        page.get_by_label("本镜字幕").fill(config["shots"][n-1].get("caption", ""))
    button(page, "预览与导出").click()
    report["preview"] = []
    button(page, "播放或暂停").click()
    for n in ids:
        uid = report["shots"][str(n)]["takes"][0]
        observed = page.wait_for_function("""id => {
            const v=document.querySelector('#viewer video')
            if (!v || !v.src.includes(id) || v.currentTime<=.1) return false
            return {clip:v.src.split('/').at(-2), caption:document.querySelector('#viewer .subtitle').textContent,
                    position:Number(document.querySelector('#viewer input[type=range]').value)}
        }""", arg=uid, timeout=9000)
        report["preview"].append(dict(number=n, **observed.json_value()))
    page.screenshot(path=root/"preview.png")
    expect(page.get_by_label("样片进度")).to_have_value(str(5*len(ids)), timeout=9000)
    started = time.monotonic()
    path = root/"movie.mp4"
    if path.exists():
        path = root/f"movie-{uuid4().hex}.mp4"
    cut = report["cut"] = download_cut(page, path)
    if cut["ratio"] != RATIOS.index(config["ratio"]) or len(cut["shots"]) != len(ids):
        raise ValueError("导出画幅或镜数错误")
    for n, entry in zip(ids, cut["shots"]):
        shot = report["shots"][str(n)]
        if (entry["clip"] != shot["takes"][0] or entry["board"] != shot["board"]
                or entry["seconds"] != 5 or entry["caption"] != config["shots"][n-1].get("caption", "")):
            raise ValueError(f"{n} 导出与采用版本不符")
    report["attempts"]["export"] = [dict(id=uuid4().hex, request=cut, status="success",
        file=path.name, sha256=checksum(path), elapsed_s=time.monotonic()-started)]
    report["export"] = inspect_export(path, cut["shots"], cut["ratio"])


def collect(root, report):
    boards = {shot["board"]: n for n, shot in report["shots"].items()}
    recorded = {item["id"] for items in report["attempts"].values() for item in items}
    jobs = sorted((read(p) for p in root.glob("*/job.json")), key=lambda j: j["created"])
    for job in jobs:
        if job["id"] in recorded:
            continue
        req = job["request"]
        kind = req["kind"]
        number = boards.get(job["id"] if kind == "board" else req.get("board"))
        key = f"{number}.{kind}" if number else kind
        attempts = report["attempts"].setdefault(key, [])
        retry = job["id"] in report.get("retries", {}).values()
        if not retry and attempts and (kind == "character" or number) and (
                kind != "video" or any(r["request"]["model"] == req["model"] for r in attempts)):
            report["duplicates"].append(job["id"])
        item = dict(id=job["id"], request=req, status=job["status"], file=output_file(kind, job["id"]))
        if job.get("sha256"):
            item["sha256"] = job["sha256"]
        if retry:
            item["reason"] = "retry"
        elif kind == "video" and attempts and req["model"] != attempts[0]["request"]["model"]:
            item["reason"] = "comparison"
        attempts.append(item)


def reopen(root, config, *, prepared="acceptance.json", videos=()):
    report = read(evidence(root, prepared))
    if (report["batch"] != root.name or report["status"] != "prepared" or report["config"] != config
            or report["submissions"] or report["errors"] or report["duplicates"]):
        raise ValueError("仅可从同一配置的已复核创作项目继续生产")
    state = read(evidence(root, "design-state.json"))
    p = studio_project(state)
    saved = read(evidence(root, config["style"]+"-design.json"))
    role, look = role_fields(config)
    character = "，".join(filter(None, (role, look)))
    portrait = report["attempts"]["character"][-1]
    if (p["title"] != config.get("title", root.name[-16:]) or (p["role"], p["look"]) != (role, look)
            or any(p[k] != saved[k] for k in ("title", "role", "look", "idea", "type", "ratio"))
            or portrait["request"]["character"] != character or portrait["request"]["style"] != config["style"]
            or p["character"]["id"] != portrait["id"]):
        raise ValueError("项目名称、角色或定妆照不符")
    if (p["engine"] != 2 or p["type"] != int(config["style"] == "anime")
            or p["ratio"] != RATIOS.index(config["ratio"]) or p["idea"] != config["story"]
            or p["step"] != 5 or p["shots"] != saved["shots"] or p["character"] != saved["character"]
            or len(p["shots"]) != len(config["select"])):
        raise ValueError("保存的工作台与设计复核不符")
    ids = set()
    for items in report["attempts"].values():
        for item in items:
            kind, uid = item["request"]["kind"], item["id"]
            job = load_job(root, uid, kind)
            path = output_file(kind, uid)
            if (kind not in ("character", "board", "motion") or uid in ids or item["file"] != path
                    or item["request"] != job["request"] or job["sha256"] != item["sha256"]
                    or checksum(evidence(root, path)) != item["sha256"]):
                raise ValueError(f"准备任务或素材不符 {uid}")
            ids.add(uid)
    if ids.union(videos) != {path.parent.name for path in root.glob("*/job.json")}:
        raise ValueError("准备批次存在未关联任务")
    for n, shot in zip(config["select"], p["shots"]):
        record = report["shots"][str(n)]
        board = report["attempts"][f"{n}.board"][-1]
        motion = report["attempts"][f"{n}.motion"][-1]
        req = board["request"]
        expected = config["shots"][n-1]
        ref = portrait["id"] if req["cue"]["presence"] in ("actor", "back") else None
        if (req["style"] != config["style"] or req["ratio"] != p["ratio"] or req["character"] != character
                or req.get("reference") != ref or req["cue"] != expected.get("cue", req["cue"])
                or req["prompt"] != shot["scale"]+"，"+shot["move"]+"。"+expected["prompt"]
                or ("framing" in config and shot["scale"] != config["framing"][n-1])
                or record["draft"] != read(root/motion["id"]/"job.json")["description"].strip()
                or record["motion"] != config.get("edits", {}).get(str(n), record["draft"]).strip()):
            raise ValueError(f"{n} 角色、分镜设定或草稿不符")
        if (record["board"] != shot["job"]["id"] or board["id"] != record["board"]
                or motion["request"]["board"] != record["board"] or motion["request"]["seconds"] != 5
                or record["motion"] != shot["cut"]["motion"].strip() or shot["seconds"] != 5
                or record["takes"] or shot["cut"].get("takes") or shot["cut"].get("job")):
            raise ValueError(f"{n} 分镜或动作关联不符")
    return report, state


def interrupted_video(root, task, expected, retries, ids):
    if (any(task.get(k) != v for k, v in expected.items()) or "profile" in task
            or task.get("seconds") != 5):
        raise ValueError("提交快照与模型、首帧或动作不符")
    uid = identifier(task["id"])
    status = task["status"]
    while (root/uid).exists():
        job = read(evidence(root, uid+"/job.json"))
        if (uid in ids or job["id"] != uid or job["kind"] != "video"
                or job["request"] != dict(expected, id=uid)):
            raise ValueError("中断视频任务与原片请求不符")
        ids.add(uid)
        if job["status"] == "success":
            path = evidence(root, uid+"/result.mp4")
            if checksum(path) != job["sha256"]:
                raise ValueError("已完成原片校验失败")
            inspect_source(path)
        if job["status"] in ("success", "queued"):
            if uid in retries:
                raise ValueError("已成功或排队中的任务不能重试")
            return dict(expected, seconds=5, id=uid, status="queued")
        if job["status"] not in ("running", "failed", "cancelled", "cancelling"):
            raise ValueError("中断任务状态异常")
        uid = identifier(retries.setdefault(uid, uuid4().hex))
        status = "submitting"
    if status != "submitting":
        raise ValueError("已接收的视频任务缺失")
    return dict(expected, seconds=5, id=uid, status=status)


def resume_group(root, config, previous):
    submitted = previous["submissions"]
    groups, _ = video_groups(config)
    if (previous["status"] not in ("failed", "running") or previous["config"] != config
            or previous["batch"] != root.name or previous["duplicates"] or not submitted
            or submitted != groups[:len(submitted)]):
        raise ValueError("只允许恢复同一工作台的未完成批次")
    pending = not (root/f"completed-{len(submitted)}.json").exists()
    snapshot = "submitted" if pending else "completed"
    state = read(evidence(root, f"{snapshot}-{len(submitted)}.json"))
    project = studio_project(state)
    models = defaultdict(list)
    for group in (submitted[:-1] if pending else submitted):
        for number in group["shots"]:
            models[number].append(group["model"])
    ids = set()
    shots = deepcopy(previous["shots"])
    retries = previous.get("retries", {}).copy()
    in_flight = {}
    for n, shot in zip(config["select"], project["shots"], strict=True):
        item = shots[str(n)]
        if pending and n in submitted[-1]["shots"]:
            if "job" not in shot["cut"]:
                raise ValueError(f"{n} 提交快照没有视频任务")
            task = shot["cut"].pop("job")
            expected = dict(kind="video", model=submitted[-1]["model"], board=item["board"], motion=item["motion"])
            in_flight[n] = interrupted_video(root, task, expected, retries, ids)
            if item["takes"] and item["takes"][-1] == in_flight[n]["id"]:
                item["takes"].pop()
        takes = shot["cut"].get("takes", [])
        if ([t["model"] for t in takes] != models[n] or [t["id"] for t in takes] != item["takes"]
                or shot["cut"].get("selected") != (item["takes"][0] if takes else None)):
            raise ValueError(f"{n} 原片版本与已完成队列不符")
        for version, take in enumerate(takes, 1):
            uid = take["id"]
            job = load_job(root, uid, "video")
            path = evidence(root, uid+"/result.mp4")
            expected = dict(id=uid, model=take["model"], board=item["board"], motion=item["motion"])
            version_data = dict(expected, version=version, seed=job["seed"])
            if "elapsed" in take:
                version_data["elapsed"] = job["seconds"]
            if (uid in ids or job["request"] != dict(expected, kind="video")
                    or take != version_data
                    or job["sha256"] != checksum(path)):
                raise ValueError(f"{n} 原片校验失败")
            inspect_source(path)
            ids.add(uid)
    for old, new in reversed(list(retries.items())):
        if old in ids and read(evidence(root, old+"/job.json"))["status"] in ("running","failed","cancelled","cancelling"):
            continue
        job = read(evidence(root, identifier(old)+"/job.json"))
        if (new not in ids or job["status"] not in ("failed","cancelled") or job["id"] != old
                or dict(job["request"], id=new) != read(evidence(root, new+"/job.json"))["request"]):
            raise ValueError("视频重试记录与原任务不符")
        ids.add(old)
    report, design = reopen(root, config, prepared="prepared.json", videos=ids)
    initial = studio_project(design)
    if any(project[k] != initial[k] for k in ("engine","type","ratio","idea","role","look","title","character","step")):
        raise ValueError("中断项目与创作设定不符")
    for n, shot, base in zip(config["select"], project["shots"], initial["shots"], strict=True):
        cut = {k:v for k,v in shot["cut"].items() if k not in ("selected","nextVersion","takes")}
        key = str(n)
        if (dict(shot, cut=cut) != base or dict(previous["shots"][key], takes=[]) != report["shots"][key]
                or shot["cut"].get("nextVersion", 1) != len(models[n])+1):
            raise ValueError(f"{n} 原片与原设计不符")
        if models[n]:
            report["versions"][key] = [1]
        if n in in_flight:
            shot["cut"]["job"] = in_flight[n]
    if pending:
        origin, = state["origins"]
        entry, = [e for e in origin["localStorage"] if e["name"] == "manai.design.v1"]
        entry["value"] = json.dumps(dict(current=0, list=[project]))
    history = f"interrupted-{uuid4().hex}.json"
    save(root/history, previous)
    report.update(submissions=submitted, shots=shots, retries=retries, crashes=previous["crashes"],
                  recoveries=[*previous.get("recoveries", []), dict(file=history, errors=previous["errors"])])
    return report, state


def run(runs, config, *, service=local_worker, prepare=False, produce=None):
    validate(config)
    if produce is not None:
        if prepare or not produce.startswith("p22-studio-"):
            raise ValueError("请选择已准备的工作台批次")
        identifier(produce.removeprefix("p22-studio-"))
        root = runs.resolve()/produce
    else:
        root = runs.resolve()/("p22-studio-"+uuid4().hex)
        root.mkdir(parents=True)
    print(root, flush=True)
    with exclusive(root.parent/"p22-driver.lock"):
        if produce:
            with exclusive(root.parent/"p22-worker.lock"):
                previous = read(evidence(root, "acceptance.json"))
                if previous["status"] == "prepared":
                    report, state = reopen(root, config)
                    save(root/"prepared.json", report)
                else:
                    report, state = resume_group(root, config, previous)
        else:
            state = None
            report = dict(batch=root.name, config=config, formal_pass=False, shots={},
                          submissions=[], attempts={}, versions={}, errors=[], crashes=[], duplicates=[])
        return drive(root, report, service, prepare, state)


def drive(root, report, service, prepare, state):
    report["status"] = "running"
    save(root/"acceptance.json", report)
    stage = "service"
    try:
        with service(root) as endpoint, sync_playwright() as pw:
            worker, url = (None, endpoint) if isinstance(endpoint, str) else endpoint
            browser = pw.chromium.launch(channel="chrome", args=LOCAL_CHROME)
            if state:
                state["origins"][0]["origin"] = url
            page = browser.new_page(viewport=dict(width=1440, height=960), storage_state=state)
            page.on("dialog", lambda dialog: dialog.accept())
            page.on("crash", lambda _: report["crashes"].append(stage))
            errors = []
            page.on("pageerror", lambda err: errors.append(str(err)))

            def wait(ready, timeout):
                def checked():
                    if worker is not None and worker.poll() is not None:
                        report["crashes"].append(stage)
                        raise ChildProcessError(f"本批推理服务已退出，退出码 {worker.returncode}")
                    return ready()
                wait_for(page, checked, timeout)

            try:
                page.goto(url+"#studio" if state else url)
                if not state:
                    stage = "design"
                    compose(page, root, report, wait)
                    stage = "motions"
                    motions(page, root, report)
                else:
                    expect(page.get_by_label("动作与运镜")).to_be_visible()
                if errors:
                    raise RuntimeError(errors)
                if prepare:
                    stage = "styles"
                    verify_styles(page, root, report, "design")
                else:
                    stage = "generate"
                    generate(page, root, report, wait)
                    if state:
                        stage = "styles"
                        verify_styles(page, root, report, "adopted")
                    stage = "export"
                    export(page, root, report)
                if errors:
                    raise RuntimeError(errors)
            finally:
                browser.close()
        report["status"] = "prepared" if prepare else "complete"
    except BaseException as exc:
        report["status"] = "failed"
        report["errors"].append(dict(stage=stage, error=repr(exc)))
        raise
    finally:
        collect(root, report)
        if report["duplicates"]:
            report["status"] = "failed"
        save(root/"acceptance.json", report)
        save(root/"performance.json", diagnose(root, report))
    if report["duplicates"]:
        raise ValueError("出现非预期重复任务")
    return root


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--prepare", action="store_true", help="完成创作复核并保存工作台，暂不提交视频")
    modes.add_argument("--produce", help="从已复核的工作台批次继续生产视频")
    args = parser.parse_args()
    temp = BACKEND/"runs"/"studio-temp"
    temp.mkdir(parents=True, exist_ok=True)
    os.environ.update(TMP=str(temp), TEMP=str(temp), TMPDIR=str(temp))
    sys.addaudithook(loopback_only)
    run(BACKEND/"runs", read(args.config), prepare=args.prepare, produce=args.produce)
