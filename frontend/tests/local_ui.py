"""Browser + real HTTP API and disk queue. Only the CUDA boundary uses fixture PNGs."""
import asyncio
from contextlib import contextmanager
import json
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time

import av
from playwright.sync_api import sync_playwright, expect

from local_gpu import BACKEND, button, loopback_only

sys.path.insert(0, str(BACKEND))
from manai.local_server import create_server

OUT = Path(".cache/local-ui")
ART = Path("src/studio/art")


class Fixtures:
    def __init__(self, root):
        self.root = root
        self.fail = True

    async def generate(self, job, progress):
        is_role = job["kind"] == "character"
        spec = job["request"]
        if is_role and "retryOf" not in spec:
            # Both initial generation and a later redo are cancelled via the browser.
            until = time.monotonic()+15
            while time.monotonic()<until:
                if progress(phase="采样", step=1, total=4):
                    return None
                await asyncio.sleep(.1)
            raise TimeoutError("Expected browser cancellation")
        if not is_role:
            assert spec["ratio"] == 0 and spec["style"] == "anime"
            if spec["cue"]["presence"]=="none":
                assert "reference" not in spec
            else:
                reference = self.root / spec["reference"] / "result.png"
                assert reference.read_bytes() == (ART/"keyart.png").read_bytes()
            if self.fail:
                self.fail = False
                self.failed = job["id"]
                raise ValueError("测试用的首次分镜失败")
            if self.failed:
                assert spec["retryOf"] == self.failed
                self.failed = None
        for step in range(1,5):
            if progress(phase="采样",step=step,total=4):
                return None
            await asyncio.sleep(.04)
        target = self.root/job["id"]/"fixture.png"
        source = "keyart" if is_role else ("anime" if "清晨" in spec["prompt"] else "film")
        shutil.copyfile(ART/(source+".png"),target)
        return target

    def release(self):
        pass


@contextmanager
def host(root, port=0, renderer=None):
    with create_server(root, port) as server:
        api = threading.Thread(target=server.serve_forever, args=(.05,),daemon=True)
        loop = asyncio.new_event_loop()
        consumer = loop.create_task(server.jobs.consume(renderer or Fixtures(root)))

        def consume():
            try:
                loop.run_until_complete(consumer)
            except asyncio.CancelledError:
                pass
            finally:
                loop.close()

        worker=threading.Thread(target=consume,daemon=True)
        api.start()
        worker.start()
        try:
            yield server.origin
        finally:
            server.shutdown()
            loop.call_soon_threadsafe(consumer.cancel)
            worker.join(timeout=3)


def run():
    sys.addaudithook(loopback_only)
    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temp, sync_playwright() as pw:
        root=Path(temp)
        browser=pw.chromium.launch(channel="chrome",args=[
            "--mute-audio","--disable-background-networking","--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"
        ])
        page=browser.new_page(viewport={"width":1440,"height":960})
        page.set_default_timeout(6000)
        errors=[]
        page.on("pageerror",lambda exc: errors.append(str(exc)))
        with host(root) as url:
            page.goto(url)
            page.get_by_label("生成方式").select_option("2")
            button(page,"观看样片").click()
            expect(page.locator("dialog .generated")).to_have_count(0)
            button(page,"关闭").click()
            page.get_by_label("故事或剧本").fill("清晨，一只纸鹤飞进来。她打开信纸。")
            page.get_by_label("创作类型").select_option("1")
            button(page.locator("#compose"),"开始创作").click()
            button(page,"确认剧本并拆分").click()
            expect(page.get_by_label("第 1 镜出镜方式")).to_have_value("none")
            page.set_viewport_size({"width":360,"height":800})
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
            page.get_by_label("第 2 镜道具").fill("星纹信纸")
            expect(page.get_by_label("第 2 镜道具")).to_have_value("星纹信纸")
            page.screenshot(path=OUT/"phone-plan.png",full_page=True)
            page.set_viewport_size({"width":1440,"height":960})
            page.get_by_label("角色名").fill("云笙")
            button(page,"生成角色图").click()
            expect(page.locator(".cover")).to_contain_text("采样 1/")
            page.context.set_offline(True)
            try:
                expect(page.locator(".cover")).to_contain_text("重连中")
            finally:
                page.context.set_offline(False)
            expect(page.locator(".cover")).to_contain_text("采样 1/")
            assert len(list(root.glob("*/job.json"))) == 1
            button(page,"取消生成").click()
            expect(page.locator(".cover")).to_contain_text("已取消")
            button(page,"重试角色图").click()
            expect(button(page,"确认角色，进入分镜")).to_be_enabled()
            button(page,"确认角色，进入分镜").click()
            button(page,"生成此镜").click()
            expect(page.get_by_role("alert")).to_contain_text("测试用的首次分镜失败")
            button(page,"重试").click()
            expect(page.get_by_text("已完成 1 / 2")).to_be_visible()
            button(page,"生成待处理分镜").click()
            page.reload()
            expect(button(page,"预览与导出")).to_be_visible()
            button(page,"预览与导出").click()
            with page.expect_download() as doc:
                button(page,"分镜 JSON").click()
            data=json.loads(doc.value.path().read_text("utf8"))
            assert not data["demo"] and data["role"]=="云笙"
            assert data["shots"][1]["cue"]["prop"]=="星纹信纸"
            links=[data["characterImage"],*[s["image"] for s in data["shots"]]]
            assert len(set(links))==3
            button(page,"导出样片").click()
            with page.expect_download(timeout=15000) as movie:
                button(page,"开始导出").click()
            with av.open(str(movie.value.path())) as media:
                assert media.duration == 8*av.time_base
                frames=[f.to_ndarray(format="rgb24") for f in media.decode(video=0)]
                assert len(frames)==8
                # Verify a real frame change and the full fixture image, not a demo sprite crop.
                assert abs(frames[0][:400].astype(float)-frames[4][:400]).mean()>10
            button(page,"返回编辑").click()
            page.get_by_label("台词 / 旁白").fill("字幕可单独编辑")
            expect(button(page,"预览成片")).to_be_visible()
            button(page,"角色设定").click()
            button(page,"重新生成角色图").click()
            button(page,"取消生成").click()
            button(page,"保留原图").click()
            button(page,"确认角色，进入分镜").click()
            expect(button(page,"预览成片")).to_be_visible()
            page.get_by_label("画面描述").fill("清晨，云笙抬起头")
            page.locator(".take").last.click()
            page.get_by_label("画面描述").fill("云笙看向纸鹤")
            button(page,"批量生成").click()
            expect(page.get_by_text("已完成 2 / 2")).to_be_visible()
            button(page,"返回分镜编辑").click()
            saved=page.locator(".still img").get_attribute("src")
            assert saved not in links
            page.screenshot(path=OUT/"board.png",full_page=True)
        with host(root,int(url.rsplit(":",1)[1])) as again:
            assert again==url
            page.reload()
            expect(page.locator(".still img")).to_have_attribute("src",saved)
            page.wait_for_function("document.querySelector('.still img').naturalWidth>0")
            assert page.request.get(url+saved).body()==(ART/"film.png").read_bytes()
            page.set_viewport_size({"width":360,"height":800})
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
            page.screenshot(path=OUT/"phone.png",full_page=True)
            button(page,"本机 AI").click()
            button(page,"演示模式").click()
            expect(page.locator(".cover .generated")).to_have_count(0)
            button(page,"演示模式").click()
            button(page,"本机 AI").click()
            button(page,"生成角色图").click()
            expect(page.locator(".cover")).to_contain_text("采样 1/")
        # Simulate a service restart while the browser still has an active attempt.
        with host(root,int(url.rsplit(":",1)[1])):
            expect(page.get_by_role("alert")).to_contain_text("上次本机服务已中断")
            button(page,"重试角色图").click()
            expect(button(page,"确认角色，进入分镜")).to_be_enabled()
            button(page,"我的项目").click()
            expect(page.locator(".projects button")).to_have_count(3)
            page.locator(".projects button").last.click()
            expect(page.locator(".still img")).to_have_attribute("src",saved)
            assert not errors,errors
        browser.close()
    print("PASS local UI + HTTP, cancellation, failure, retry, batch, export, restore and restart (fixture renderer)")


if __name__=="__main__":
    run()
