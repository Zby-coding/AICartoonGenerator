"""Headless Chrome, real local HTTP queue + file export. Only inference uses test media."""
import asyncio
import time
from pathlib import Path
import shutil
import sys
import tempfile
import av
from playwright.sync_api import sync_playwright, expect

from local_gpu import button, loopback_only
from local_ui import ART, host
from manai.media import convert

OUT = Path(".cache/video-ui")


class Renderer:
    def __init__(self, root):
        self.root = root
        self.movie = root/"source.mp4"
        self.requests = []
        self.hold = False
        convert("-f","lavfi","-i","testsrc2=s=640x360:d=5:r=24","-c:v","libx264",str(self.movie))

    def release(self):
        pass

    async def generate(self, job, progress):
        req=job["request"]
        self.requests.append(req)
        out=self.root/job["id"]/"fixture"
        if req["kind"] == "motion":
            out.write_text("0–1秒 抬头\n1–3秒 凝视窗外\n3–5秒 微笑",encoding="utf8")
        elif req["kind"] == "video":
            deadline = time.monotonic()+10
            while self.hold and time.monotonic()<deadline:
                if progress():
                    return None
                await asyncio.sleep(.05)
            for i in range(5):
                if progress(step=i, phase="采样"):
                    return None
                await asyncio.sleep(.2)
            shutil.copyfile(self.movie,out)
        else:
            shutil.copyfile(ART/("keyart.png" if req["kind"]=="character" else "anime.png"),out)
        return out


def check_library(page, url, root):
    storage = 'manai.design.v1'
    original = page.evaluate('key => JSON.parse(localStorage.getItem(key))', storage)
    button(page,'我的项目').click()
    with page.expect_download() as download:
        button(page,'备份项目库').click(timeout=2000)
    archive = root/'library.zip'
    download.value.save_as(archive)
    button(page,'关闭').click()
    button(page,'我的项目').click()
    page.evaluate('key => localStorage.setItem(key, "other tab")', storage)
    backup_requests = []
    page.on('request', lambda req: backup_requests.append(req.url) if req.url.endswith('/library/backup') else None)
    button(page,'备份项目库').click()
    expect(page.locator('.library-backup [role=status]')).to_contain_text('项目库已变更')
    assert not backup_requests
    page.evaluate('([key, db]) => localStorage.setItem(key, JSON.stringify(db))', [storage, original])
    page.reload()
    with page.context.browser.new_context(viewport={'width':390,'height':844}) as context:
        other = context.new_page()
        other.goto(url)
        for size in (1,2):
            if size == 1:
                button(other,'展开导航').click()
            button(other,'我的项目').filter(visible=True).click()
            other.locator('input[accept=".zip"]').set_input_files(archive)
            expect(other.locator('#dialog')).not_to_be_visible()
            other.reload()
            db = other.evaluate('key => JSON.parse(localStorage.getItem(key))',storage)
            assert len(db['list']) == size and db['current'] == size-1
            take = db['list'][-1]['shots'][0]['cut']
            assert len(take['takes']) == 2 and take['selected'] == take['takes'][0]['id']
            previous = (original if size == 1 else db)['list'][0]['shots'][0]['cut']
            assert take['selected'] != previous['selected']
            expect(other.locator('.motion-tag')).to_have_text('已采用 V1')
            other.wait_for_function("document.querySelector('.take-preview')?.readyState>=2")
        button(other,'我的项目').click()
        other.evaluate('key => localStorage.setItem(key, "other tab")', storage)
        other.locator('input[accept=".zip"]').set_input_files(archive)
        expect(other.locator('#dialog')).to_contain_text('项目库已变更')
        other.reload()
        assert other.evaluate('key => localStorage.getItem(key)',storage) == 'other tab'
    assert page.evaluate('key => JSON.parse(localStorage.getItem(key))',storage) == original


def run():
    sys.addaudithook(loopback_only)
    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        root=Path(tmp)
        renderer=Renderer(root)
        browser=pw.chromium.launch(channel="chrome",args=["--mute-audio","--disable-background-networking"])
        page=browser.new_context(viewport={"width":1440,"height":960}).new_page()
        page.set_default_timeout(10000)
        errors=[]
        page.on("pageerror",lambda exc:errors.append(str(exc)))
        page.on("dialog",lambda d:d.accept())
        def click(name):
            button(page,name).click()
        def wait_video(expression):
            for _ in range(80):
                if page.evaluate(expression):
                    return
                time.sleep(.05)
            raise AssertionError(expression)
        def layout(label):
            for size in (1440,1024,800,390,320):
                page.set_viewport_size({"width":size,"height":910})
                assert page.evaluate("document.documentElement.scrollWidth<=innerWidth"), (label,size)
                if size in (1440,390):
                    page.screenshot(path=OUT/f"{label}-{size}.png",full_page=True)
            page.set_viewport_size({"width":1440,"height":960})
        with host(root,renderer=renderer) as url:
            page.goto(url)
            page.get_by_label("生成方式").select_option("2")
            page.get_by_label("创作类型").select_option("1")
            page.get_by_label("故事或剧本").fill("雪落在屋顶。小满靠近窗台。她抬头看雪。")
            button(page.locator("#compose"),"开始创作").click()
            click("确认剧本并拆分")
            click("确认整套设定并定妆")
            click("批量生成")
            expect(page.get_by_text("已完成 3 / 3")).to_be_visible()
            click("生成动态视频")
            field=page.get_by_label("动作与运镜")
            expect(field).to_have_value("0–1秒 抬头\n1–3秒 凝视窗外\n3–5秒 微笑")
            expect(page.locator(".motion-queue")).to_have_count(0)
            field.fill("雪花飘落，镜头推近。")
            click("快速")
            page.get_by_label("选择镜头 01").check()
            page.get_by_label("选择镜头 03").check()
            click("生成选中镜头 (2)")
            page.reload()
            expect(page.locator(".motion-work .workhead")).to_contain_text("2 镜动态",timeout=12000)
            vids=[r for r in renderer.requests if r["kind"]=="video"]
            assert len(vids)==2 and all(r["model"]=="wan" for r in vids)
            assert any(r["motion"]=="雪花飘落，镜头推近。" for r in vids)
            click("高质量")
            page.get_by_label("选择镜头 01").check()
            page.get_by_label("选择镜头 02").check()
            click("重做本镜视频")
            expect(page.locator(".version-list>div")).to_have_count(2)
            expect(page.get_by_label("选择镜头 01")).not_to_be_checked()
            expect(page.get_by_label("选择镜头 02")).to_be_checked()
            page.get_by_label("选择镜头 02").uncheck()
            expect(page.locator(".motion-tag")).to_have_text("已采用 V1")
            assert renderer.requests[-1]["model"]=="h3"
            click("对比")
            click("同步重播")
            wait_video("[...document.querySelectorAll('.compare-pair video')].every(v=>v.currentTime>0)")
            click("全部暂停")
            click("采用 V2")
            click("采用 V1")
            expect(page.locator(".motion-shots button").first).to_be_visible()
            verified = []
            page.on('response',lambda r:verified.append(r.status) if r.url.endswith('/api/videos/available') else None)
            click('快速')
            button(page,'按当前档选缺片').click(timeout=1500)
            expect(button(page,'生成选中镜头 (1)')).to_be_enabled()
            expect(page.get_by_label('选择镜头 02')).to_be_checked()
            expect(page.get_by_label('选择镜头 01')).not_to_be_checked()
            click('高质量')
            click('按当前档选缺片')
            expect(button(page,'生成选中镜头 (2)')).to_be_enabled()
            expect(page.get_by_label('选择镜头 03')).to_be_checked()
            click('查看同配置 V2')
            expect(page.locator('.watch-version')).to_contain_text('正在预览 V2')
            expect(page.locator('.motion-tag')).to_have_text('已采用 V1')
            assert verified == [200,200] and len([r for r in renderer.requests if r['kind']=='video'])==3
            click('预览 V1 · Wan 2.2 · 快速')
            page.get_by_label('选择镜头 02').uncheck()
            page.get_by_label('选择镜头 03').uncheck()
            check_library(page,url,root)
            layout("motion")
            page.set_viewport_size({"width":390,"height":844})
            page.evaluate("window.scrollTo(0,0)")
            page.locator(".motion-shots button").nth(1).click()
            expect(page.locator(".shot-heading")).to_contain_text("02 / 03")
            click("极速试片")
            single=button(page,"生成本镜视频")
            expect(single).to_contain_text("第 02 镜 · 极速试片")
            expect(single).to_be_in_viewport(ratio=1)
            click("批量选择")
            click("选未生成")
            expect(page.get_by_label("选择镜头 02")).to_be_checked()
            expect(button(page,"生成选中镜头 (1)")).to_be_enabled()
            click("收起批量")
            expect(button(page,"生成整集 · 3 镜")).not_to_be_visible()
            page.locator(".motion-shots button").first.click()
            click("高质量")
            click("预览 V2 · H3 · 高质量")
            expect(page.locator(".watch-version")).to_contain_text("正在预览 V2")
            expect(page.locator(".motion-tag")).to_have_text("已采用 V1")
            click("对比")
            expect(button(page,"结束对比")).to_be_in_viewport(ratio=1)
            expect(page.locator(".compare-pair b")).to_have_text("已采用")
            expect(button(page.locator(".compare-pair"),"采用 V2")).to_be_enabled()
            assert page.locator(".render-tools").bounding_box()["y"]<page.locator(".take-versions").bounding_box()["y"]
            click("已选 1 镜")
            click("收起批量")
            expect(page.locator(".compare-pair video")).to_have_count(2)
            click("结束对比")
            expect(page.locator(".watch-version")).to_contain_text("正在预览 V2")
            click("预览 V1 · Wan 2.2 · 快速")
            expect(page.locator(".watch-version")).to_have_count(0)
            page.set_viewport_size({"width":1440,"height":960})
            assert len([r for r in renderer.requests if r["kind"]=="video"])==3
            expect(button(page,"删除").last).to_be_disabled()
            peer = page.context.new_page()
            peer.goto(url)
            original = peer.evaluate("""() => {
                const key = 'manai.design.v1', saved = localStorage.getItem(key)
                const library = JSON.parse(saved), copy = structuredClone(library.list[library.current])
                const cut = copy.shots[copy.index].cut
                cut.selected = cut.takes[1].id
                copy.title = '另一个采用 V2 的项目'
                library.list.push(copy)
                localStorage.setItem(key, JSON.stringify(library))
                return saved
            }""")
            peer.close()
            requests = []
            page.on("request", lambda req: requests.append(req.url) if req.url.endswith("/delete") else None)
            click("快速")
            button(page,"删除").first.click()
            expect(page.get_by_text("项目库已变更，请刷新后再删除")).to_be_visible(timeout=3000)
            assert not requests
            page.reload()
            expect(button(page,"删除").first).to_be_disabled()
            page.evaluate("""() => {
                const key = 'manai.design.v1', library = JSON.parse(localStorage.getItem(key))
                const copy = library.list.pop(), shot = copy.shots[copy.index]
                const active = library.list[library.current]
                Object.assign(active.shots[active.index], {otherCut:shot.cut, otherJob:shot.job})
                localStorage.setItem(key, JSON.stringify(library))
            }""")
            page.reload()
            expect(button(page,"删除").first).to_be_disabled()
            page.evaluate("""() => {
                const key = 'manai.design.v1', db = JSON.parse(localStorage.getItem(key))
                delete db.list[db.current].shots[0].otherCut.selected
                localStorage.setItem(key, JSON.stringify(db))
            }""")
            page.reload()
            expect(button(page,"删除").first).to_be_disabled(timeout=1000)
            page.evaluate("data => localStorage.setItem('manai.design.v1', data)", original)
            page.reload()
            expect(button(page,"删除").first).to_be_enabled()
            button(page,"删除").first.click()
            expect(page.locator(".version-list>div")).to_have_count(1)
            click("进入时间线")
            expect(page.locator(".cut-stage h3")).to_have_text("镜头 01")
            page.get_by_label("入片时长").select_option("6")
            expect(page.locator(".loop-replay")).to_have_count(0)
            page.get_by_label("超出 5 秒").select_option("loop")
            click("预览第 01 镜循环接点 00:05")
            click("暂停第 01 镜循环接点 00:05")
            expect(page.locator(".loop-check [role=status]")).to_contain_text("接点前")
            click("继续第 01 镜循环接点 00:05")
            wait_video("document.querySelector('#viewer video')?.currentTime>4")
            wait_video("""(() => {
                const video = document.querySelector('#viewer video')
                return video?.paused && Math.abs(video.currentTime-.96)<.1
                    && Math.abs(Number(document.querySelector('#viewer input').value)-5.96)<.01
            })()""")
            expect(page.locator(".loop-check [role=status]")).to_contain_text("预览结束")
            clip=page.locator("#viewer video").evaluate("v=>v.src")
            page.route(clip,lambda route:route.fulfill(status=404))
            click("编辑镜头 02")
            click("编辑镜头 01")
            expect(page.locator("#viewer [role=alert]")).to_be_visible()
            click("预览第 01 镜循环接点 00:05")
            expect(page.locator(".loop-check [role=status]")).to_contain_text("加载失败")
            page.unroute(clip)
            click("预览第 01 镜循环接点 00:05")
            expect(page.locator("#viewer video")).to_be_visible()
            expect(page.locator(".loop-check [role=status]")).to_contain_text("预览结束",timeout=7000)
            page.get_by_label("本镜字幕").fill("窗外下起了雪。")
            layout("timeline")
            click("编辑镜头 03")
            click("预览与导出")
            expect(button(page,"预览第 01 镜循环接点 00:05")).to_be_visible()
            click("调整第 01 镜片尾")
            expect(page.locator(".cut-stage h3")).to_have_text("镜头 01")
            expect(page.get_by_label("超出 5 秒")).to_have_value("loop")
            click("预览与导出")
            click("播放或暂停")
            wait_video("document.querySelector('#viewer video')?.currentTime > .2")
            click("播放或暂停")
            seek=page.get_by_label("样片进度")
            def jump(*values):
                seek.evaluate("""(el,values)=>{for(const n of values){
                  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(el,n)
                  el.dispatchEvent(new Event('input',{bubbles:true}))
                }}""",values)
            jump(4.4,1.2,3.5,2.35)
            wait_video("!document.querySelector('#viewer video').seeking && Math.abs(document.querySelector('#viewer video').currentTime-2.35)<.03")
            jump(5.5)
            wait_video("Math.abs(document.querySelector('#viewer video').currentTime-.5)<.1")
            jump(6.1)
            expect(page.locator("#viewer img")).to_be_visible()
            jump(10.1)
            expect(page.locator("#viewer video")).to_be_visible()
            click("导出 MP4")
            with page.expect_download(timeout=40000) as export:
                click("开始合成")
            export.value.save_as(OUT/"mix.mp4")
            with av.open(str(OUT/"mix.mp4")) as movie:
                assert movie.streams.video[0].codec_context.name=="h264"
                assert len(list(movie.decode(video=0)))==336
            click("动态视频")
            renderer.hold = True
            click("生成整集 · 3 镜")
            queued = page.locator('.motion-shots button').filter(has_text='视频排队')
            expect(queued).to_have_count(2,timeout=6500)
            queued.last.click()
            key = page.evaluate("""() => {
                const db=JSON.parse(localStorage.getItem('manai.design.v1')), p=db.list[db.current]
                return p.shots[p.index].cut.job.id
            }""")
            click('优先生成本镜')
            expect(page.get_by_text('已移至队首',exact=False)).to_be_visible()
            renderer.hold = False
            for _ in range(100):
                if renderer.requests[-1]['id'] == key:
                    break
                time.sleep(.04)
            assert renderer.requests[-1]['id'] == key
            expect(button(page,"停止队列")).to_be_visible()
            click("停止队列")
            expect(page.locator(".motion-queue")).to_have_count(0,timeout=15000)
            expect(page.locator(".motion-work .workhead")).to_contain_text("2 镜动态")
            check_corrupt_storage(page,url)
            assert not errors,errors
        browser.close()
    print("PASS motion drafts, batch/reload, version compare, rollback, deletion, mixed playback, MP4, cancellation")


def check_corrupt_storage(page, url):
    try:
        page.evaluate("localStorage.setItem('manai.design.v1','{unfinished edit')")
        page.goto(url+'/#studio')
        page.reload()
        expect(page.locator('.saved')).to_contain_text('仅本次有效')
        expect(button(page,'我的项目')).to_be_visible()
        button(page,'我的项目').click()
        expect(page.locator('.library-backup')).to_be_visible()
        expect(button(page,'备份项目库')).to_be_disabled()
        expect(button(page,'恢复备份')).to_be_disabled()
        assert page.evaluate("localStorage.getItem('manai.design.v1')") == '{unfinished edit'
        button(page,'关闭').click()
        bad = '{"current":-1,"list":[{"title":"保留我","shots":[]}]}'
        page.evaluate('(value) => localStorage.setItem("manai.design.v1", value)', bad)
        page.goto(url+'/#studio')
        page.reload()
        expect(page.locator('.saved')).to_contain_text('仅本次有效')
        button(page,'我的项目').click()
        expect(button(page,'备份项目库')).to_be_disabled()
        assert page.evaluate("localStorage.getItem('manai.design.v1')") == bad
    finally:
        page.evaluate("localStorage.removeItem('manai.design.v1')")


if __name__=="__main__":
    run()
