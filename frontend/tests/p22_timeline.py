"""P2.2 §7.3. Work only on copies of an audited six-shot studio project."""
import argparse
from copy import deepcopy
import shutil
import sys
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from accept_media import check_pictures, inspect_export
from p22_batch import local_worker, loopback_only
from p22_catalog import Batch, batch_path, checksum, evidence, identifier, read, review_dir
from p22_production import audit_production
from p22_studio import button, download_cut, project
from manai.pipeline import save


def check_edit(cut, original, alternate, *, final):
    expected = deepcopy(original)
    shots = expected["shots"]
    shots[0].update(seconds=3, offset=.5)
    shots[2].update(seconds=6, tail="hold")
    shots[3].update(seconds=6, tail="loop")
    if final:
        shots[4]["clip"] = alternate
    else:
        del shots[5]["clip"]
    if cut != expected:
        raise ValueError("实际下载请求的时长、入点、片尾、版本或字幕与精剪方案不符")


def preview(page, shots):
    button(page, "预览与导出").click()
    button(page, "播放或暂停").click()
    seen = []
    start = 0
    for i, shot in enumerate(shots, 1):
        # Sample the extended parts as well, so a reversed hold/loop fails in preview.
        for at in ([.6, 5.5] if shot["seconds"] > 5 else [.6]):
            sample = page.wait_for_function("""t => {
                const v=document.querySelector('#viewer video')
                const img=document.querySelector('#viewer img')
                const position=Number(document.querySelector('#viewer input').value)
                if(position<t || !(v?.readyState>=2 || img?.naturalWidth))return false
                return {position,source:(v||img).src.split('/').at(-2),time:v?.currentTime,
                        caption:document.querySelector('#viewer .subtitle').textContent}
            }""", arg=start+at, timeout=8500).json_value()
            t = sample["position"] - start + shot["offset"]
            clock = t % 5 if shot["tail"] == "loop" else min(t, 119/24)
            if (sample["source"] != shot.get("clip", shot["board"]) or sample["caption"] != shot["caption"]
                    or sample["position"] >= start+shot["seconds"]
                    or ("clip" in shot and abs(sample["time"]-clock) > .25)):
                raise ValueError(f"第 {i} 镜连续预览素材、入点、片尾或字幕不符 {sample}")
            seen.append(dict(number=i, **sample))
        start += shot["seconds"]
    expect(page.get_by_label("样片进度")).to_have_value("30", timeout=8000)
    return seen


def edit(page, root, original, alternate):
    def select(n):
        button(page, f"编辑镜头 {n:02}").click()

    button(page, "进入时间线").click()
    for n, duration in [(1,3),(3,6),(4,6)]:
        select(n)
        page.get_by_label("入片时长").select_option(str(duration))
        if n == 1:
            slider = page.get_by_label("入点", exact=True)
            slider.press("Home")
            for _ in range(5):
                slider.press("ArrowRight")
            expect(slider).to_have_value("0.5")
        else:
            page.get_by_label("超出 5 秒").select_option("loop" if n == 4 else "hold")
    history = []
    def choose(n, uid):
        select(n)
        before = project(page)["shots"]
        page.get_by_label("素材").select_option(uid)
        after = project(page)["shots"]
        cut = before[n-1]["cut"]
        if uid:
            cut["selected"] = uid
        else:
            del cut["selected"]
        if before != after:
            raise ValueError(f"第 {n} 镜切换破坏了版本或其他镜头")
        history.append(dict(number=n, selected=uid or None))

    choose(5, alternate)
    choose(5, original["shots"][4]["clip"])
    choose(6, "")
    results = []
    for final, filename in [(False,"mixed.mp4"), (True,"timeline.mp4")]:
        if final:
            button(page, "编辑时间线").click()
            choose(5, alternate)
            choose(6, original["shots"][5]["clip"])
        shots = project(page)["shots"]
        playlist = [dict(seconds=s["seconds"], caption=s["caption"], board=s["job"]["id"],
                         **{k:s["cut"].get(k,default) for k,default in (("offset",0),("tail","hold"))},
                         **({"clip":s["cut"]["selected"]} if s["cut"].get("selected") else {})) for s in shots]
        seen = preview(page, playlist)
        path = root/filename
        cut = download_cut(page, path)
        check_edit(cut, original, alternate, final=final)
        if cut["shots"] != playlist:
            raise ValueError("预览和下载使用了不同的时间线")
        save(path.with_suffix(".json"), page.context.storage_state())
        results.append(dict(file=filename, sha256=checksum(path), cut=cut, preview=seen,
                            media=inspect_export(path, playlist, 0, standard=True),
                            max_picture_error=check_pictures(path, playlist, 0)))
    return dict(versions=history, exports=results)


def run(source):
    batch = Batch(source)
    production = "A01" if batch.config["style"] == "film" else "A02"
    verified = audit_production(source, batch.config, production=production)
    if verified["status"] != "passed":
        raise ValueError(verified["errors"])
    original = batch.data["cut"]
    alternate = batch.data["shots"]["5"]["takes"][1]
    state = read(evidence(source, "adopted-state.json"))
    root = review_dir(source)/("timeline-"+uuid4().hex)
    root.mkdir()
    print(root, flush=True)
    fingerprints = {"movie.mp4":checksum(source/"movie.mp4")}
    for key, items in batch.data["attempts"].items():
        if key == "export":
            continue
        for row in items:
            uid = identifier(row["id"])
            folder = root/uid
            folder.mkdir()
            for name in (uid+"/job.json", row["file"]):
                path = evidence(source, name)
                shutil.copy2(path, folder/path.name)
            fingerprints[row["file"]] = row["sha256"]
    posts = []
    with local_worker(root) as (_, url), sync_playwright() as pw:
        state["origins"][0]["origin"] = url
        browser = pw.chromium.launch(channel="chrome", args=["--mute-audio","--disable-background-networking","--disable-gpu"])
        page = browser.new_page(storage_state=state, viewport=dict(width=1440,height=960))
        page.on("request", lambda req: posts.append(req.url) if req.method == "POST" else None)
        page.goto(url+"/#studio")
        results = edit(page, root, original, alternate)
        browser.close()
    if posts != [url+"/api/export"]*2:
        raise ValueError("出现非预期提交")
    for name, digest in fingerprints.items():
        if checksum(source/name) != digest or name != "movie.mp4" and checksum(root/name) != digest:
            raise ValueError(f"原素材改变 {name}")
    save(root/"timeline-report.json", dict(batch=source.name, status="passed", sources=fingerprints,
         loop_frame=456, hold_frame=312, **results))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", required=True)
    sys.addaudithook(loopback_only)
    run(batch_path(parser.parse_args().batch))
