"""Opt-in, loopback-only browser acceptance for the embedded CUDA image service."""
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
import traceback
from uuid import uuid4

from playwright.sync_api import Error as PlaywrightError, sync_playwright, expect

BACKEND = Path(__file__).resolve().parents[2] / "backend"
LOCAL_CHROME = ["--mute-audio", "--disable-background-networking", "--disable-component-update",
                "--proxy-server=http://127.0.0.1:1", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"]
HOME = Path(os.getenv("MANAI_COMFYUI", r"D:\ComfyUIV9.5-AiDrawing\ComfyUIV9.5\ComfyUI-V9.5"))
ROOT = BACKEND / "runs" / ("p0-" + time.strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:6])


def loopback_only(event, args):
    if event in {"socket.connect", "socket.sendto", "socket.sendmsg", "socket.bind"}:
        if args[0].family in (socket.AF_INET, socket.AF_INET6) and args[1][0] not in ("127.0.0.1", "::1"):
            raise PermissionError("Local verification only")


def start(port=0, *, root=None, batch_worker=False):
    root = root or ROOT
    path = root / "server.log"
    with path.open("ab") as log:
        offset = log.tell()
        process = subprocess.Popen([HOME / "python/python.exe", "-B", "-s", "-X", "utf8", "-u",
                                    "-m", "manai.local_server", "--port", str(port), "--root", str(root),
                                    *(["--batch-worker"] if batch_worker else [])],
                                   cwd=BACKEND, stdout=log, stderr=log,
                                   env={**os.environ, "DO_NOT_TRACK":"1", "HF_HUB_OFFLINE":"1",
                                        "TRANSFORMERS_OFFLINE":"1","HF_HUB_DISABLE_TELEMETRY":"1",
                                        "OTEL_SDK_DISABLED":"true"})
    for _ in range(120):
        with path.open("rb") as log:
            log.seek(offset)
            output = log.read().decode("utf8", errors="replace")
        if process.poll() is not None:
            raise RuntimeError(output[-1200:])
        match = re.search(r"(http://127\.0\.0\.1:\d+) PID "+str(process.pid)+r"\s", output)
        if match:
            return process, match[1]
        time.sleep(.1)
    stop(process)
    raise TimeoutError("server startup")


def stop(process):
    if process.poll() is None:
        process.terminate()
        process.wait(timeout=15)


def button(page, name):
    return page.get_by_role("button", name=name, exact=True)


def loaded(page, selector, width, height):
    page.wait_for_function("""([selector,w,h])=>{
        const img=document.querySelector(selector)
        return img && img.naturalWidth===w && img.naturalHeight===h
    }""", arg=[selector,width,height], timeout=10000)
    return page.locator(selector).get_attribute("src").split("/")[-2]


def run():
    sys.addaudithook(loopback_only)
    # Restrict native HTTP clients in the test process tree as well. This does not
    # change the machine's network settings or the user's normal Chrome profile.
    os.environ.update(HTTP_PROXY="http://127.0.0.1:1", HTTPS_PROXY="http://127.0.0.1:1",
                      ALL_PROXY="http://127.0.0.1:1", NO_PROXY="127.0.0.1,localhost,::1",
                      DO_NOT_TRACK="1", OTEL_SDK_DISABLED="true", DOTNET_CLI_TELEMETRY_OPTOUT="1",
                      POWERSHELL_TELEMETRY_OPTOUT="1")
    ROOT.mkdir(parents=True)
    print("Evidence:", ROOT, flush=True)
    proc, url = start()
    report = {"api_pid": proc.pid, "events":[]}
    seen = set()
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome", args=LOCAL_CHROME)
            page = browser.new_page(viewport={"width":1440,"height":960})
            page.context.route("**/*", lambda route: route.continue_()
                               if route.request.url.startswith(url+"/") else route.abort())
            page.set_default_timeout(10000)
            page.on("pageerror", lambda err: print(err.stack,flush=True))
            errors = []
            page.on("pageerror",lambda err: errors.append(str(err)))

            def capture(res):
                if not res.url.startswith(url+"/api/images") or res.url.endswith(".png"):
                    return
                try:
                    data = res.json()
                except PlaywrightError:
                    # A cancel or navigation aborts any pending status poll.
                    return
                signature = (data.get("id"),data.get("status"),data.get("phase"),data.get("step"))
                if signature not in seen:
                    seen.add(signature)
                    report["events"].append(data)
                    print(signature, data.get("error",""), flush=True)

            page.on("response",capture)
            page.goto(url+"/#studio")
            button(page,"演示模式").click()
            button(page,"本机 AI").click()
            button(page,"动漫漫剧").click()
            button(page,"生成角色图").click()
            # Four-step sampling is fast enough that a backoff-based assertion can miss it.
            page.wait_for_function("""() => /采样 [1-3]\\//.test(document.querySelector('.cover').innerText)
                || !!document.querySelector('.local-actions [role=alert]')""",timeout=180000)
            button(page,"取消生成").click()
            expect(page.locator(".cover")).to_contain_text("已取消",timeout=90000)
            button(page,"重试角色图").click()
            expect(button(page,"确认角色，进入分镜")).to_be_enabled(timeout=180000)
            role = loaded(page,".cover img",640,640)
            page.screenshot(path=ROOT/"role.png",full_page=True)
            button(page,"确认角色，进入分镜").click()
            expect(page.locator(".monitor h3")).to_contain_text("窗前相遇")
            # Deliberately interrupt access to this test's own portrait for one attempt.
            original = ROOT/role/"result.png"
            held = ROOT/role/"reference.hold"
            original.rename(held)
            try:
                button(page,"生成此镜").click()
                expect(button(page,"重试")).to_be_visible(timeout=60000)
                expect(page.get_by_role("alert")).to_be_visible()
                page.screenshot(path=ROOT/"error.png",full_page=True)
            finally:
                held.rename(original)
            button(page,"重试").click()
            expect(page.get_by_text("已完成 1 / 6")).to_be_visible(timeout=180000)
            page.screenshot(path=ROOT/"queue.png",full_page=True)
            button(page,"返回分镜编辑").click()
            board = loaded(page,".still img",1024,576)
            page.screenshot(path=ROOT/"board.png",full_page=True)
            for key in (role,board):
                job = json.loads((ROOT/key/"job.json").read_text("utf8"))
                record = json.loads((ROOT/key/"report.json").read_text("utf8"))["stages"][job["kind"]]
                assert record["pid"] == job["pid"] == proc.pid
                assert "RTX 4060" in job["gpu"] and job["step"]==job["total"]==4
                previous=job["request"]["retryOf"]
                first=json.loads((ROOT/previous/"job.json").read_text("utf8"))
                assert first["status"]==("cancelled" if key==role else "failed")
                if key == role:
                    interrupted = json.loads((ROOT/previous/"report.json").read_text("utf8"))
                    assert "execution_interrupted" in interrupted["stages"]["character"]["events"]
                    assert first["step"] >= 1
                else:
                    assert "找不到角色参考图" in first["error"]
                assert not (ROOT/previous/"result.png").exists()
                assert "execution_success" in record["events"]
                report[job["kind"]] = job
            assert report["board"]["request"]["reference"] == role
            graph = json.loads((ROOT/board/"board.json").read_text("utf8"))
            assert graph["load"]["inputs"]["image"] == role+"/result.png"
            assert graph["reference"]["class_type"] == "ReferenceLatent"
            # Interrupt a real storyboard redo, then return to the previous successful image.
            before = (ROOT/board/"result.png").read_bytes()
            with page.expect_response(lambda response: response.url == url+"/api/images"
                                      and response.request.method == "POST") as redo:
                button(page,"生成此镜").click()
            redo_id = redo.value.json()["id"]
            page.wait_for_function("""() => [...document.querySelectorAll('.qrow .state')]
                .some(el => /采样 [1-3]\\//.test(el.innerText))""",timeout=180000)
            button(page,"取消").click()
            expect(page.locator(".qrow .state").filter(has_text="已取消")).to_have_count(1,timeout=90000)
            cancelled = json.loads((ROOT/redo_id/"job.json").read_text("utf8"))
            stage = json.loads((ROOT/redo_id/"report.json").read_text("utf8"))["stages"]["board"]
            assert cancelled["status"] == "cancelled" and cancelled["step"] >= 1
            assert cancelled["request"]["reference"] == role
            assert cancelled["pid"] == stage["pid"] == proc.pid
            assert "execution_interrupted" in stage["events"]
            assert not (ROOT/redo_id/"result.png").exists()
            report["cancelled_board"] = cancelled
            page.screenshot(path=ROOT/"cancel.png",full_page=True)
            button(page,"保留原图").click()
            expect(page.get_by_text("已完成 1 / 6")).to_be_visible()
            button(page,"返回分镜编辑").click()
            assert loaded(page,".still img",1024,576)==board
            assert (ROOT/board/"result.png").read_bytes() == before
            stop(proc)
            proc, restarted = start(int(url.rsplit(":",1)[-1]))
            assert restarted==url
            report["restart_pid"]=proc.pid
            page.reload()
            assert loaded(page,".still img",1024,576)==board
            assert loaded(page,".actor img",640,640)==role
            for key in (role,board):
                data = page.request.get(url+"/api/images/"+key+"/image.png").body()
                assert data == (ROOT/key/"result.png").read_bytes()
                report[key] = hashlib.sha256(data).hexdigest()
            page.set_viewport_size({"width":390,"height":844})
            page.screenshot(path=ROOT/"phone.png",full_page=True)
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
            assert not errors,errors
            browser.close()
            report["result"]="pass"
            print("PASS embedded GPU, portrait and board cancellation, retry, restore, restart",flush=True)
    except Exception:
        report["result"]="failed"
        report["error"]=traceback.format_exc()
        raise
    finally:
        stop(proc)
        (ROOT/"acceptance.json").write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf8")


if __name__=="__main__":
    run()
