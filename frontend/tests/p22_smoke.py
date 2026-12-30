"""Drive the acceptance tool without loading weights. Never count this as GPU evidence."""
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

from local_gpu import LOCAL_CHROME, button
from local_ui import host
from video_ui import Renderer
from p22 import exercise, read, resume, save
from accept_media import check_pictures
from p22_evidence import verify


def check_voice_settings(url, state):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome", args=LOCAL_CHROME)
        page = browser.new_page(storage_state=state)
        page.goto(url + "/#studio")
        button(page.get_by_role("navigation", name="创作步骤"), "预览导出").click()
        button(page, "配音设置").click()
        default = page.get_by_label("项目默认配音")
        override = page.get_by_label("镜头 2 音色")
        expect(default).to_have_value("")
        default.select_option("Serena")
        override.select_option("Vivian")
        button(page, "关闭").click()
        page.reload()
        button(page, "配音设置").click()
        expect(default).to_have_value("Serena")
        expect(override).to_have_value("Vivian")
        browser.close()


if __name__ == "__main__":
    cache = Path(".cache")
    cache.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=cache) as tmp:
        root = Path(tmp).resolve()
        renderer = Renderer(root)
        with host(root, renderer=renderer) as url:
            results = exercise(url, root)
            check_voice_settings(url, root/"2.json")
        models = [req["model"] for req in renderer.requests if req["kind"] == "video"]
        assert models == ["wan", "wan", "h3", "wan"], models
        assert [item["ratio"] for item in results] == [2, 1]
        assert all(item["frames"] == 240 for item in results)
        previous = dict(status="failed", error="测试中断")
        save(root/"acceptance.json", previous)
        video = next(root.glob("*/result.mp4"))
        for path in (video, root/"2.json"):
            original = path.read_bytes()
            path.write_bytes(original + b" ")
            try:
                resume(root)
            except ValueError as error:
                assert "校验" in str(error)
            else:
                raise AssertionError("modified media or project resumed")
            assert read(root/"acceptance.json") == previous and not list(root.glob("interrupted-*.json"))
            path.write_bytes(original)
        resume(root)
        assert read(next(root.glob("interrupted-*.json"))) == previous
        save(root/"acceptance.json", dict(status="pass"))
        try:
            resume(root)
        except ValueError as error:
            assert "只读" in str(error)
        else:
            raise AssertionError("successful batch was reopened")
        first, second = read(root/"2-cut.json")["shots"]
        for wrong in (dict(first, tail="hold"), dict(first, clip=None)):
            try:
                check_pictures(root/"2.mp4", [wrong, second], 2)
            except ValueError as error:
                assert "画面" in str(error)
            else:
                raise AssertionError("incorrect source or tail passed")
        try:
            verify(root, results)
        except ValueError as error:
            assert "推理报告" in str(error)
        else:
            raise AssertionError("fixture media passed GPU acceptance")
        print("PASS P2.2 browser driver (fixture only)")
