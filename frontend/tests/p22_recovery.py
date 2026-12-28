"""P2.2 R01–R12. Disrupt only our private service and copied project."""
import argparse
from collections import Counter
from copy import deepcopy
import json
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit
from uuid import uuid4

import psutil
from playwright.sync_api import expect, sync_playwright

from accept_media import check_pictures, inspect_export, inspect_source
from p22_batch import local_worker, loopback_only
from p22_catalog import batch_path, checksum, evidence, load_job, read, studio_project
from p22_episode import copy_episode, verify_copies
from p22_evidence import check_take
from p22_production import check_design_asset
from p22_studio import button, project
from manai.pipeline import save


def check_restore(before, after):
    expected = deepcopy(before)
    cut = expected["shots"][0]["cut"]
    previous = cut["job"]
    current = after["shots"][0]["cut"]["job"]
    if (current["id"] != previous["id"] or current["total"] != previous["total"]
            or not previous["step"] <= current["step"] <= previous["total"]):
        raise ValueError("恢复后任务编号或采样进度不符")
    cut["job"] = current
    if expected != after:
        raise ValueError("恢复后项目、草稿或版本发生变化")


def check_redo(before, after, number, uid):
    expected = deepcopy(before)
    cut = expected[number-1]["cut"]
    if cut.pop("job")["status"] != "failed":
        raise ValueError("重试前没有失败记录")
    added = after[number-1]["cut"]["takes"][-1]
    if added["id"] != uid or added["version"] != cut["nextVersion"]:
        raise ValueError("重试任务与新增版本不符")
    cut["takes"].append(added)
    cut["nextVersion"] += 1
    if after != expected:
        raise ValueError("单镜重做改变了其他镜头、既有版本或采用记录")


def wait(page, check, timeout=25):
    end = time.monotonic()+timeout
    while time.monotonic() < end:
        result = check()
        if result:
            return result
        page.wait_for_timeout(300)
    raise TimeoutError(page.locator("body").inner_text()[-500:])


def select(page, n):
    page.locator(".motion-shots button").nth(n-1).click()


def cut(page, n):
    return project(page)["shots"][n-1]["cut"]


def submit(page, n, action="重做本镜视频"):
    select(page, n)
    with page.expect_request("**/api/videos") as request:
        button(page, action).click()
    return request.value.post_data_json["id"]


def watch(page, n, uid, status, *, sampling=False, timeout=30):
    def matches():
        job = cut(page, n).get("job", {})
        if job.get("id") != uid or job.get("offline"):
            return
        if job["status"] == "failed" and status != "failed":
            raise RuntimeError(job)
        if job["status"] == status and (not sampling or job.get("phase") == "采样" and job.get("step", 0)>0):
            return job
    return wait(page, matches, timeout)


def open_project(pw, profile, url, posts, errors, original=None):
    browser = pw.chromium.launch_persistent_context(profile, channel="chrome", viewport=dict(width=1440,height=960),
        args=["--mute-audio","--disable-gpu","--disable-background-networking",
              "--proxy-server=http://127.0.0.1:1","--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])
    page = browser.pages[0]
    page.set_default_timeout(15000)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("dialog", lambda dialog: dialog.accept())
    def capture(request):
        if request.method == "POST":
            posts.append(dict(path=urlsplit(request.url).path, data=request.post_data_json))
    page.on("request", capture)
    if original:
        other = deepcopy(original)
        other["title"] = "采用另一版本的隔离项目"
        second = other["shots"][1]["cut"]
        second["selected"] = second["takes"][1]["id"]
        library = json.dumps(dict(current=0, list=[original,other]))
        page.add_init_script("if(!localStorage.getItem('manai.design.v1'))"
                             f"localStorage.setItem('manai.design.v1',{json.dumps(library)})")
    page.goto(url+"/#studio")
    expect(page.locator(".motion-work")).to_be_visible()
    return page


def client(pw, profile, url, posts, errors, original, record):
    page = open_project(pw, profile, url, posts, errors, original)
    select(page, 2)
    deletes = button(page, "删除")
    expect(deletes).to_have_count(2)
    expect(deletes.first).to_be_disabled()
    expect(deletes.last).to_be_disabled()
    expect(page.get_by_text("其他镜头或画风已采用")).to_be_visible()
    record("R10", protected=[t["id"] for t in cut(page,2)["takes"]])
    button(page, "极速试片").click()

    # Lose only the acknowledgement, after the real server has accepted the job.
    accepted = []
    def drop_ack(route):
        response = route.fetch()
        accepted.append(response.json())
        route.abort("connectionreset")
    page.route("**/api/videos", drop_ack, times=1)
    first = submit(page, 1)
    wait(page, lambda: cut(page,1).get("job",{}).get("offline"))
    connected = watch(page, 1, first, "running", timeout=90)
    if accepted[0]["id"] != first or [p["data"]["id"] for p in posts] != [first, first]:
        raise ValueError("断线后未用原编号恢复")
    record("R03", accepted=accepted[0], reconnected=connected)
    watch(page, 1, first, "running", sampling=True, timeout=600)
    original_project = project(page)
    page.reload()
    refreshed = watch(page, 1, first, "running")
    before = project(page)
    check_restore(original_project, before)
    record("R01", before=original_project["shots"][0]["cut"]["job"], after=refreshed, project=original_project)
    page.context.close()
    page = open_project(pw, profile, url, posts, errors)
    reopened = watch(page, 1, first, "running")
    after = project(page)
    check_restore(before, after)
    record("R02", before=refreshed, after=reopened, project=after)
    return page, first


def interrupt(page, worker, first, record):
    second = submit(page, 2)
    watch(page, 2, second, "queued")
    third = submit(page, 3)
    queued = watch(page, 3, third, "queued")
    button(page, "取消本镜任务").click()
    cancelled = watch(page, 3, third, "cancelled")
    record("R04", before=queued, after=cancelled)
    select(page, 1)
    running = watch(page, 1, first, "running", sampling=True, timeout=600)
    child, = [p for p in psutil.Process(worker.pid).children() if first in " ".join(p.cmdline())]
    button(page, "取消本镜任务").click()
    stopped = watch(page, 1, first, "cancelled", timeout=90)
    following = watch(page, 2, second, "running", timeout=90)
    if child.is_running():
        raise ValueError("取消后推理进程仍存活")
    record("R05", before=running, after=stopped, exited_pid=child.pid, following=following)
    motion = submit(page, 4, "AI 设计")
    video = submit(page, 5)
    waiting = [watch(page,n,key,"queued") for n,key in [(4,motion),(5,video)]]
    running = watch(page, 2, second, "running", sampling=True, timeout=600)
    select(page, 2)
    if worker.poll() is not None:
        raise RuntimeError("测试服务提前退出")
    subprocess.run(["taskkill.exe","/PID",str(worker.pid),"/T","/F"], check=True, capture_output=True)
    worker.wait(timeout=20)
    wait(page, lambda: cut(page,2)["job"].get("offline"))
    return running, waiting


def recover(page, running, waiting, root, record):
    failed = watch(page, 2, running["id"], "failed")
    if "中断" not in failed.get("error",""):
        raise ValueError("中断原因丢失")
    expect(page.get_by_role("alert")).to_contain_text("中断")
    record("R07", before=running, after=failed)
    wait(page, lambda: "job" not in cut(page,4) and "job" not in cut(page,5), 1200)
    resumed = [read(root/j["id"]/"job.json") for j in waiting]
    if (any(j["status"]!="success" for j in resumed)
            or cut(page,4).get("motionSource") != waiting[0]["board"]
            or cut(page,4)["motion"] != resumed[0]["description"]
            or cut(page,5)["takes"][-1]["id"] != waiting[1]["id"]):
        raise ValueError("重启后动作或视频未恢复")
    record("R06", before=waiting, after=resumed, video=inspect_source(root/waiting[1]["id"]/"result.mp4"))
    before = project(page)["shots"]
    retry = submit(page, 2)
    wait(page, lambda: "job" not in cut(page,2), 1000)
    after = project(page)["shots"]
    check_redo(before, after, 2, retry)
    old, new = [read(root/uid/"job.json") for uid in (failed["id"],retry)]
    if (retry == failed["id"] or new["status"] != "success"
            or dict(old["request"],id=retry) != new["request"]):
        raise ValueError("重试参数或编号不符")
    record("R08", failed=old, retry=new, media=inspect_source(root/retry/"result.mp4"))
    record("R11", before=before, after=after)


def export_again(page, root, record):
    button(page, "进入时间线").click()
    for n, seconds in [(1,4),(2,6)]:
        button(page, f"编辑镜头 {n:02}").click()
        page.get_by_label("入片时长").select_option(str(seconds))
    button(page, "预览与导出").click()
    before = project(page)
    button(page, "导出 MP4").click()
    with page.expect_event("requestfailed", predicate=lambda req: req.url.endswith("/api/export")) as cancelled:
        button(page, "开始合成").click()
        wait(page, lambda: any(root.glob("tmp*/*.mp4")))
        button(page, "取消导出").click()
    wait(page, lambda: not any(root.glob("tmp*")))
    path = root/"recovered.mp4"
    with page.expect_request("**/api/export") as submitted, page.expect_download(timeout=120000) as download:
        button(page, "开始合成").click()
    download.value.save_as(path)
    request = submitted.value.post_data_json
    if (project(page) != before or request != cancelled.value.post_data_json
            or [s["seconds"] for s in request["shots"]] != [4,6,5,5,5,5]):
        raise ValueError("取消导出后剪辑或项目丢失")
    shots = request["shots"]
    record("R12", cancelled=cancelled.value.failure, request=request, sha256=checksum(path),
           media=inspect_export(path, shots, 0, standard=True), max_picture_error=check_pictures(path, shots, 0))


def regenerate(page, root, record):
    button(page, "动态视频").click()
    select(page, 6)
    handwritten = cut(page,6)["motion"]+"。"
    page.get_by_label("动作与运镜").fill(handwritten)
    changes = []
    for n in (4,6):
        select(page, n)
        previous = project(page)["shots"][n-1]
        button(page, "返回分镜").click()
        with page.expect_request("**/api/images") as request:
            button(page, "生成此镜").click()
        board = request.value.post_data_json["id"]
        expect(page.get_by_text("已完成 6 / 6")).to_be_visible(timeout=300000)
        if board == previous["job"]["id"]:
            raise ValueError("首帧未重生")
        if n == 4:
            with page.expect_request("**/api/videos") as draft:
                button(page, "生成动态视频").click()
            uid = draft.value.post_data_json["id"]
            wait(page, lambda: cut(page,n).get("motionSource") == board, 300)
            job = read(root/uid/"job.json")
            if (previous["cut"]["motionSource"] != previous["job"]["id"] or
                    job["kind"] != "motion" or job["request"]["board"] != board or
                    cut(page,n)["motion"] != job["description"]):
                raise ValueError("AI 草稿未跟随新首帧")
        else:
            button(page, "生成动态视频").click()
            expect(page.get_by_label("动作与运镜")).to_have_value(handwritten)
            if cut(page,n) != previous["cut"]:
                raise ValueError("首帧重生改写了手动动作")
        current = project(page)["shots"][n-1]
        if current["job"]["id"] != board or current["cut"]["takes"] != previous["cut"]["takes"]:
            raise ValueError("重生后分镜或历史版本不符")
        changes.append(dict(number=n, before=previous, after=current))
    record("R09", changes=changes)


def verify_jobs(root, posts, originals, cases):
    sent = [p["data"]["id"] for p in posts if p["path"] in ("/api/images","/api/videos")]
    known = {path.parent.name for path in root.glob("*/job.json")} - originals
    first = cases["R03"]["accepted"]["id"]
    if len(known) != 9 or Counter(sent) != Counter([*known, first]):
        raise ValueError(f"提交与独立任务目录不符 {sent}, {known}")
    jobs = {key:read(root/key/"job.json") for key in known}
    cancelled = jobs[cases["R04"]["before"]["id"]]
    if "pid" in cancelled or cancelled["status"] != "cancelled":
        raise ValueError("已取消的排队任务仍被执行")
    if Counter(j["status"] for j in jobs.values()) != {"success":6, "failed":1, "cancelled":2}:
        raise ValueError("最终队列状态不符")
    if any("/delete" in post["path"] for post in posts):
        raise ValueError("出现意外删除请求")
    for uid, item in jobs.items():
        if item["status"] != "success":
            continue
        job = load_job(root, uid, item["kind"])
        if job["kind"] != "video":
            check_design_asset(root, job, 0)
            continue
        worker = read(evidence(root, uid+"/report.json"))
        if (job["request"].get("profile") != "draft"
                or job["sha256"] != checksum(evidence(root, uid+"/result.mp4"))):
            raise ValueError("试片档位、校验值或断言开关不符")
        item["inference"] = check_take(root/uid, job, worker, allow_draft=True)
    return jobs


def run(source):
    if not __debug__:
        raise ValueError("推理检查要求启用 Python 断言")
    root = source.parent/("p22-custom-"+uuid4().hex)
    batch, fingerprints = copy_episode(source, root)
    originals = {path.parent.name for path in root.glob("*/job.json")}
    project_data = studio_project(read(evidence(source, "adopted-state.json")))
    result = dict(batch=batch.root.name, status="running", cases={}, posts=[], errors=[], sources=fingerprints)
    report = root/"recovery-report.json"
    def record(number, **data):
        result["cases"][number] = data
        save(report, result)
        print(time.strftime("%H:%M:%S"), number, flush=True)
    save(report, result)
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile, sync_playwright() as pw:
            with local_worker(root) as (worker,url):
                result["service"] = dict(url=url, pid=worker.pid)
                page, first = client(pw, profile, url, result["posts"], result["errors"], project_data, record)
                running, waiting = interrupt(page, worker, first, record)
            with local_worker(root, port=urlsplit(url).port) as (restarted,address):
                if address != url:
                    raise RuntimeError("服务地址变化")
                result["service"]["restarted_pid"] = restarted.pid
                recover(page, running, waiting, root, record)
                export_again(page, root, record)
                regenerate(page, root, record)
                save(root/"recovered-state.json", page.context.storage_state())
                page.context.close()
            result["jobs"] = verify_jobs(root, result["posts"], originals, result["cases"])
        verify_copies(source, root, fingerprints)
        if result["errors"] or set(result["cases"]) != {f"R{i:02}" for i in range(1,13)}:
            raise RuntimeError("存在页面错误或未完成场景")
        result["status"] = "passed"
    except BaseException as exc:
        result["status"] = "failed"
        result["errors"].append(str(exc))
        raise
    finally:
        save(report, result)
    print("PASS R01–R12", report, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", required=True)
    sys.addaudithook(loopback_only)
    run(batch_path(parser.parse_args().batch))
