"""Opt-in Chrome acceptance against the real, isolated local inference queue."""
import argparse
import os
import re
import subprocess
import sys
import time
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from local_gpu import BACKEND, LOCAL_CHROME, button, loopback_only, start, stop

sys.path.insert(0, str(BACKEND))
from manai.pipeline import read, save
from accept_media import check_pictures, inspect_export
from manai.metrics import checksum
from p22_batch import output_file
from p22_catalog import evidence, load_job, studio_project
from p22_evidence import verified_jobs, verify


def adopted_files(root):
    files = []
    boards = {}
    for ratio in (2, 1):
        if ratio == 1 and not (root/"1.json").exists():
            continue
        state = f"{ratio}.json"
        project = studio_project(read(evidence(root, state)))
        if project["engine"] != 2 or project["ratio"] != ratio or project["type"] != ratio-1:
            raise ValueError("项目或画幅不符")
        files += [state, f"{ratio}-adopted.png"]
        models = ["h3", "wan"] if ratio == 2 else ["wan", None]
        for shot, model in zip(project["shots"], models, strict=True):
            board, cut = shot["job"]["id"], shot["cut"]
            request = load_job(root, board, "board")["request"]
            if (request["ratio"] != ratio or request["reference"] != project["character"]["id"]
                    or request["style"] != ("anime" if ratio == 2 else "film") or board in boards
                    or cut["motionSource"] != board or cut.get("job")):
                raise ValueError("首帧、角色或动作来源不符")
            boards[board] = cut["motion"].strip()
            selected = cut.get("selected")
            if model is None and not selected:
                continue
            req = load_job(root, selected, "video")["request"]
            if (req["board"], req["motion"], req["model"]) != (board, cut["motion"].strip(), model):
                raise ValueError("采用版本、首帧或动作不符")
    for path in root.glob("*/job.json"):
        uid = path.parent.name
        kind = read(evidence(root, uid+"/job.json"))["kind"]
        job = load_job(root, uid, kind)
        if kind == "motion" and boards.get(job["request"]["board"]) != job["description"].strip():
            raise ValueError("项目与原动作草稿不符")
        files += [uid+"/job.json", output_file(kind, uid)]
        if (path.parent/"report.json").exists():
            files.append(uid+"/report.json")
    return {name: checksum(evidence(root, name)) for name in files}


def resume(root):
    previous = read(evidence(root, "acceptance.json"))
    if previous.get("status") not in ("running", "failed"):
        raise ValueError("成功批次只读")
    files = adopted_files(root)
    manifest = root/"adopted-files.json"
    if not manifest.exists():
        # Old releases only recorded digests at final export. Recheck the original media first.
        if len(verified_jobs(root)) != (14 if (root/"1.json").exists() else 8):
            raise ValueError("未采用或不完整的旧任务，拒绝重复生成")
        save(manifest, files)
    elif files != read(evidence(root, manifest.name)):
        raise ValueError("项目、任务或素材校验失败，保留原批次")
    save(root/f"interrupted-{uuid4().hex}.json", previous)


def wait_for(page, ready, timeout):
    end = time.monotonic() + timeout
    last = None
    while not ready():
        state = page.locator('[aria-live="polite"], .motion-shots small').all_inner_texts()
        if state != last:
            print(time.strftime("%H:%M:%S"), state, flush=True)
            last = state
        errors = page.get_by_role("alert").all_inner_texts()
        if errors or any("生成失败" in item or "已取消" in item for item in state):
            raise RuntimeError((state, errors))
        if time.monotonic() >= end:
            raise TimeoutError((state, page.locator("body").inner_text()[-500:]))
        page.wait_for_timeout(1000)


def generate(page, root, ratio):
    def click(name):
        button(page, name).click()

    def checkpoint(name):
        page.screenshot(path=root/f"{ratio}-{name}.png", full_page=True)
        if name == "adopted":
            save(root/f"{ratio}.json", page.context.storage_state())
            save(root/"adopted-files.json", adopted_files(root))

    square = ratio == 2
    script = ("女孩林溪在海边举起一枚蓝色玻璃珠。她转过头，海风吹起白色围巾。" if square else
              "青年阿岚在温室里轻轻抬起一片绿叶。她微笑着看向叶尖的水滴。")
    page.get_by_label("生成方式").select_option("2")
    page.get_by_label("画面比例").select_option(str(ratio))
    page.get_by_label("创作类型").select_option("1" if square else "0")
    page.get_by_label("故事或剧本").fill(script)
    button(page.locator("#compose"), "开始创作").click()
    click("确认剧本并拆分")
    page.get_by_label("角色名", exact=True).fill("林溪" if square else "阿岚")
    click("确认整套设定并定妆")
    wait_for(page, button(page, "批量生成").is_visible, 600)
    click("批量生成")
    wait_for(page, page.get_by_text("已完成 2 / 2").is_visible, 900)
    checkpoint("boards")
    click("生成动态视频")
    wait_for(page, lambda: page.locator(".motion-queue").count() == 0 and
             bool(page.get_by_label("动作与运镜").input_value().strip()), 600)
    checkpoint("motion")
    click("快速")
    if square:
        click("全选")
        click("生成选中镜头 (2)")
    else:
        click("生成本镜视频")
    expect(button(page, "停止队列")).to_be_visible()
    checkpoint("submitted")
    page.reload()
    count = 2 if square else 1
    wait_for(page, page.get_by_text(re.compile(f"{count} 镜动态 /")).is_visible, 10800)
    checkpoint("wan")
    if square:
        before = {p: checksum(p) for p in root.glob("*/result.*")}
        click("高质量")
        click("重做本镜视频")
        expect(button(page, "停止队列")).to_be_visible()
        checkpoint("redo")
        wait_for(page, lambda: page.locator(".version-list>div").count() == 2, 10800)
        assert all(checksum(p) == value for p, value in before.items()), "redo changed existing media"
        expect(page.locator(".motion-tag")).to_have_text("已采用 V1")
        click("对比")
        click("同步重播")
        wait_for(page, lambda: page.evaluate("""() => {
            const pair = [...document.querySelectorAll('.compare-pair video')];
            return pair.length === 2 && pair.every(v => v.currentTime > .2)
        }"""), 15)
        checkpoint("compare")
        click("全部暂停")
        for version in (2, 1, 2):
            click(f"采用 V{version}")
            expect(page.locator(".motion-tag")).to_have_text(f"已采用 V{version}")
    checkpoint("adopted")


def export(page, root, ratio):
    button(page, "进入时间线").click()
    page.get_by_label("入片时长").select_option("6")
    page.get_by_label("超出 5 秒").select_option("loop" if ratio == 2 else "hold")
    captions = ["借一抹海的蓝。", "把风也带回家。"] if ratio == 2 else ["雨停了。", "叶尖还留着一滴光。"]
    for i, text in enumerate(captions, 1):
        button(page, f"编辑镜头 {i:02d}").click()
        page.get_by_label("本镜字幕").fill(text)
    page.screenshot(path=root/f"{ratio}-timeline.png", full_page=True)
    button(page, "预览与导出").click()
    button(page, "播放或暂停").click()
    for i, text in enumerate(captions):
        expect(page.locator("#viewer .subtitle")).to_have_text(text, timeout=9000)
        if i == 0 or ratio == 2:
            wait_for(page, lambda: page.evaluate("document.querySelector('#viewer video')?.currentTime > .2"), 5)
        else:
            expect(page.locator("#viewer img")).to_be_visible()
        page.screenshot(path=root/f"{ratio}-preview-{i}.png")
    expect(page.get_by_label("样片进度")).to_have_value("10", timeout=12000)
    button(page, "导出 MP4").click()
    with page.expect_request("**/api/export") as req, page.expect_download(timeout=90000) as download:
        button(page, "开始合成").click()
    path = root/f"{ratio}.mp4"
    download.value.save_as(path)
    payload = req.value.post_data_json
    save(root/f"{ratio}-cut.json", payload)
    shots = payload["shots"]
    assert payload["ratio"] == ratio and [s["caption"] for s in shots] == captions
    assert [s["seconds"] for s in shots] == [6, 4]
    assert shots[0]["tail"] == ("loop" if ratio == 2 else "hold")
    models = [read(root/s["clip"]/"job.json")["request"]["model"] if s.get("clip") else None for s in shots]
    assert models == (["h3", "wan"] if ratio == 2 else ["wan", None]), models
    return dict(ratio=ratio, models=models, sha256=checksum(path), **inspect_export(path, shots, ratio),
                max_picture_error=check_pictures(path, shots, ratio))


def exercise(url, root):
    results = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", args=LOCAL_CHROME)
        for ratio in (2, 1):
            state = root/f"{ratio}.json"
            saved = read(state) if state.exists() else None
            if saved:
                saved["origins"][0]["origin"] = url
            page = browser.new_page(viewport={"width":1440, "height":960}, storage_state=saved)
            page.set_default_timeout(15000)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("dialog", lambda dialog: dialog.accept())
            try:
                page.goto(url + ("/#studio" if saved else "/"))
                if not saved:
                    generate(page, root, ratio)
                results.append(export(page, root, ratio))
                assert not errors, errors
                print(results[-1], flush=True)
            except BaseException:
                page.screenshot(path=root/f"{ratio}-error.png", full_page=True)
                raise
            finally:
                page.close()
        browser.close()
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    if not __debug__:
        parser.error("acceptance requires Python assertions")
    parser.add_argument("--resume", help="replay adopted cuts and generate any unstarted edition")
    args = parser.parse_args()
    runs = BACKEND/"runs"
    if args.resume:
        if not re.fullmatch(r"p22-\d{8}-\d{6}-[0-9a-f]{6}", args.resume):
            parser.error("expected a P2.2 run name")
        root = (runs/args.resume).resolve()
        if root != runs.resolve()/args.resume or not (root/"server.log").is_file():
            parser.error("unknown run")
        if not (root/"2.json").is_file():
            parser.error("no completed square edition")
    else:
        root = runs/("p22-" + time.strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:6])
        root.mkdir(parents=True)
    print(root, flush=True)
    os.environ.update(TMP=str(root), TEMP=str(root), TMPDIR=str(root), NO_PROXY="127.0.0.1,localhost,::1",
                      HTTP_PROXY="http://127.0.0.1:1", HTTPS_PROXY="http://127.0.0.1:1")
    sys.addaudithook(loopback_only)
    # Windows releases this byte-range lock even when a long acceptance run crashes.
    import msvcrt
    with (root/"acceptance.lock").open("a+b") as lock:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        if args.resume:
            resume(root)
        report = {"status":"running"}
        save(root/"acceptance.json", report)
        proc = None
        try:
            proc, url = start(root=root)
            result = exercise(url, root)
            report.update(status="pass", exports=result, jobs=verify(root, result))
        except BaseException as error:
            report.update(status="failed", error=repr(error))
            if proc and proc.poll() is None:
                # Stop this test's child inference worker as well as its HTTP server.
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], check=False)
            raise
        finally:
            if proc:
                stop(proc)
            save(root/"acceptance.json", report)
        print("PASS", root/"acceptance.json")


if __name__ == "__main__":
    main()
