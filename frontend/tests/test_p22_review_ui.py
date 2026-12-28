"""Offline browser contract for the review UI. No real batch is read or updated."""
from pathlib import Path
import sys
import unittest

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from manai.media import convert


class ReviewPageTests(unittest.TestCase):
    def test_comparison_playback_drafts_and_independent_scores(self):
        html = Path(__file__).with_name("visual_review.html").read_bytes()
        dimensions = ["角色一致性", "人体结构", "动作执行", "场景连续性", "画面稳定性"]
        defects = ["严重变脸", "肢体畸形", "无故增加人物"]
        movie = convert("-f", "lavfi", "-i", "testsrc2=size=160x90:rate=24:duration=5", "-c:v",
                        "libx264", "-movflags", "frag_keyframe+empty_moov", "-f", "mp4", "-")
        image = convert("-f", "lavfi", "-i", "color=blue:size=160x90", "-frames:v", "1",
                        "-f", "image2pipe", "-c:v", "png", "-")

        def clip(uid, model):
            return dict(id=uid, model=model, seed="515", parameters=dict(steps=20), motion="风吹树叶",
                        video=f"/{uid}.mp4", board="/board.png", frames=["/frame.png"],
                        applicable=dimensions[2:], automatic=dict(status="pass"),
                        review=dict(scores={}, comments={}, defects=[], status="pending",
                                    average=None, revision=0))

        clips = [clip("w1", "wan"), clip("w2", "wan"), clip("h1", "h3")]
        shot = dict(number=3, story="雨过天晴", prompt="无人 <b>空镜</b>", presence="none", clips=clips,
                    pairs=[dict(wan="w1", h3="h1", valid=True, reasons=[]),
                           dict(wan="w2", h3="h1", valid=False, reasons=["首帧不同"])])
        second = dict(shot, clips=[clip("other", "h3")], ratio="1:1", style="anime", pairs=[])
        records = []
        errors = []

        def respond(route):
            req = route.request
            if req.url.endswith("/api/review"):
                if req.method == "GET":
                    return route.fulfill(json=dict(batch="ui-test", dimensions=dimensions,
                                                   defects=defects, shots=[dict(shot, ratio="16:9", style="film"), second]))
                record = req.post_data_json
                records.append(record)
                if len(records) == 1:
                    return route.fulfill(status=409, json=dict(error="版本冲突"))
                review = dict(record, revision=1, status="fail", average=None)
                clips[0]["review"] = review
                return route.fulfill(json=review)
            if req.url.endswith(".js"):
                return route.fulfill(body=Path(__file__).with_name("visual_review.js").read_bytes(),
                                     content_type="text/javascript")
            if req.url.endswith(".mp4"):
                return route.fulfill(body=movie, content_type="video/mp4")
            if req.url.endswith(".png"):
                return route.fulfill(body=image, content_type="image/png")
            return route.fulfill(body=html, content_type="text/html; charset=utf-8")

        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome", args=["--mute-audio", "--disable-background-networking"])
            page = browser.new_page()
            page.set_default_timeout(7000)
            page.on("pageerror", lambda err: errors.append(str(err)))
            page.route("**/*", respond)
            page.goto("http://127.0.0.1:39401/")
            expect(page.get_by_text("无人 <b>空镜</b>", exact=True)).to_be_visible()
            expect(page.get_by_text("有效对照", exact=True)).to_be_visible()
            page.get_by_role("button", name="同步重播").click()
            page.wait_for_function("() => [...document.querySelectorAll('video')].every(v=>v.currentTime>.1)")
            page.get_by_role("button", name="全部暂停").click()
            page.get_by_role("button", name="关键帧 1").first.click()
            expect(page.get_by_role("dialog").locator("img")).to_be_visible()
            page.keyboard.press("Escape")
            wan = page.get_by_role("region", name="Wan", exact=True)
            expect(wan.get_by_label("角色一致性评分")).to_have_count(0)
            wan.get_by_label("动作执行评分").select_option("3")
            wan.get_by_label("动作执行评语").fill("动作较慢")
            wan.get_by_label("无故增加人物").check()
            page.get_by_label("Wan 原片").select_option("w2")
            expect(page.get_by_text("首帧不同", exact=False)).to_be_visible()
            page.get_by_label("选择镜头").select_option("1")
            expect(page.locator("video")).to_have_count(1)
            expect(page.get_by_label("H3 原片")).to_have_value("other")
            page.get_by_label("选择镜头").select_option("0")
            page.get_by_label("Wan 原片").select_option("w1")
            expect(wan.get_by_label("动作执行评语")).to_have_value("动作较慢")
            save = wan.get_by_role("button", name="保存评价")
            save.click()
            expect(wan.get_by_text("版本冲突", exact=False)).to_be_visible()
            save.click()
            expect(wan.get_by_text("不合格", exact=True)).to_be_visible()
            self.assertEqual(records[-1], dict(id="w1", revision=0, scores={"动作执行":3},
                                               comments={"动作执行":"动作较慢"}, defects=["无故增加人物"]))
            page.reload()
            expect(wan.get_by_label("动作执行评语")).to_have_value("动作较慢")
            page.set_viewport_size(dict(width=390, height=844))
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth<=innerWidth"))
            self.assertEqual(errors, [])
            browser.close()
