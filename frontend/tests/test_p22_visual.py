"""Human decisions must never be inferred from automatic checks."""
import tempfile
import json
from pathlib import Path
import unittest

from PIL import Image
from p22_visual import Review
from manai.media import convert
from manai.metrics import checksum
from manai.pipeline import save, read
from manai.local_images import Conflict

from p22_visual import DIMENSIONS, DEFECTS, evaluate, compare_pair


class EvaluationTests(unittest.TestCase):
    def test_thresholds_and_incomplete_scores(self):
        for scores, status in [([3,4,4,4,5], "pass"), ([3,4,4,4,4], "fail"),
                               ([5,5,5,5,2], "fail"), ([5,5,5,5], "pending")]:
            with self.subTest(scores=scores):
                self.assertEqual(evaluate("actor", dict(zip(DIMENSIONS, scores)), {}, [])["status"], status)
        for defect in DEFECTS:
            self.assertEqual(evaluate("actor", {}, {}, [defect])["status"], "fail")
            self.assertEqual(evaluate("actor", dict.fromkeys(DIMENSIONS, 5), {}, [defect])["status"], "fail")

    def test_empty_shot_excludes_people(self):
        scores = dict(zip(DIMENSIONS[2:], [3,4,5]))
        result = evaluate("none", scores, {DIMENSIONS[-1]:"稳定"}, [])
        self.assertEqual((result["status"], result["average"]), ("pass", 4))
        with self.assertRaises(ValueError):
            evaluate("none", dict.fromkeys(DIMENSIONS, 5), {}, [])
        for value in (True, 0, 6, 3.1, "4"):
            with self.assertRaises(ValueError):
                evaluate("hands", {DIMENSIONS[1]:value}, {}, [])

    def test_only_identical_conditions_can_form_a_pair(self):
        wan = dict(id="a", model="wan", board_hash="abc", motion="回头", story="寻找", prompt="侧身",
                   cue={"scene":"桥上"}, style="film", ratio="16:9", number=2)
        h3 = dict(wan, id="b", model="h3")
        self.assertTrue(compare_pair(wan, h3)["valid"])
        for key in ("board_hash", "motion", "story", "prompt", "style", "ratio", "cue", "number"):
            with self.subTest(key=key):
                self.assertFalse(compare_pair(wan, dict(h3, **{key:"other"}))["valid"])


def fixture(parent):
    root = parent/("p22-studio-"+"a"*32)
    root.mkdir()
    uid, wan, h3 = ("a"*32, "b"*32, "c"*32)
    cue = dict(presence="none", scene="清晨", prop="灯")
    attempts = {}
    for key, req in [
        (uid, dict(kind="board", character="小舟", ratio=0, style="film", prompt="远景。日出", cue=cue)),
        (wan, dict(kind="video", model="wan", motion="雾散", board=uid)),
        (h3, dict(kind="video", model="h3", motion="雾散", board=uid))
    ]:
        folder = root/key
        folder.mkdir()
        req["id"] = key
        save(folder/"job.json", dict(id=key, seed=42, request=req, kind=req["kind"], status="success"))
        if key == uid:
            path = folder/"result.png"
            Image.new("RGB", (320, 180), "blue").save(path)
        else:
            path = folder/"result.mp4"
            convert("-f", "lavfi", "-i", "testsrc2=size=320x180:duration=5:rate=24", "-c:v", "libx264", str(path))
        attempts.setdefault("1."+req["kind"], []).append(dict(id=key, status="success", request=req,
                                                              sha256=checksum(path)))
    cut = dict(ratio=0, shots=[dict(board=uid, clip=wan, caption="日出", seconds=5)])
    attempts["export"] = [dict(request=cut, status="success", file="movie.mp4", sha256="x")]
    config = dict(ratio="16:9", style="film", story="天亮了", shots=[dict(prompt="日出", cue=cue)], select=[1])
    save(root/"acceptance.json", dict(status="complete", config=config, batch=root.name, cut=cut, attempts=attempts,
        versions={"1":[1]}, shots={"1":dict(board=uid, motion="雾散", takes=[wan,h3])}))
    return root


class RecordedReviews(unittest.TestCase):
    def test_ratings_survive_restart_without_modifying_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = fixture(Path(tmp))
            before = {p:p.stat().st_mtime_ns for p in root.rglob("*")}
            review = Review(root)
            shot = review.snapshot()["shots"][0]
            self.assertTrue(shot["pairs"][0]["valid"])
            wan, h3 = shot["clips"]
            self.assertGreaterEqual(len(wan["frames"]), 3)
            self.assertTrue(all(review.files[url].is_file() for url in wan["frames"]))
            self.assertEqual(h3["review"]["status"], "pending")
            data = dict(id=wan["id"], scores=dict.fromkeys(DIMENSIONS[2:], 4),
                        comments={DIMENSIONS[2]:"动作清晰"}, defects=[], revision=0)
            self.assertEqual(review.record(data)["status"], "pass")
            with self.assertRaises(Conflict):
                review.record(data)
            review.record(dict(data, revision=1, defects=[DEFECTS[-1]]))
            saved = Review(root).snapshot()["shots"][0]["clips"]
            self.assertEqual(saved[0]["review"]["revision"], 2)
            self.assertEqual(saved[0]["review"]["status"], "fail")
            self.assertEqual(saved[1]["review"]["status"], "pending")
            self.assertEqual(len(read(review.directory/"history.json")[wan["id"]]), 2)
            self.assertEqual(before, {p:p.stat().st_mtime_ns for p in root.rglob("*")})

    def test_live_page_persists_scores_and_allows_only_same_origin_edits(self):
        import threading
        from playwright.sync_api import expect, sync_playwright
        from p22_review_server import server
        with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
            root = fixture(Path(tmp))
            with server(Review(root)) as http:
                thread = threading.Thread(target=http.serve_forever, daemon=True)
                thread.start()
                browser = pw.chromium.launch(channel="chrome", args=["--mute-audio", "--disable-background-networking"])
                try:
                    page = browser.new_page()
                    page.set_default_timeout(6000)
                    page.goto(http.origin)
                    expect(page.get_by_text("有效对照", exact=True)).to_be_visible()
                    page.get_by_role("button", name="同步重播").click()
                    page.wait_for_function("() => [...document.querySelectorAll('video')].every(v=>v.currentTime>.1)")
                    page.get_by_role("button", name="全部暂停").click()
                    wan = page.get_by_role("region", name="Wan", exact=True)
                    for label in DIMENSIONS[2:]:
                        wan.get_by_label(label+"评分").select_option("4")
                    wan.get_by_label("动作执行评语").fill("动作自然")
                    wan.get_by_role("button", name="保存评价").click()
                    expect(wan.get_by_text("已存版本 1")).to_be_visible()
                    page.reload()
                    expect(wan.get_by_label("动作执行评语")).to_have_value("动作自然")
                    api = page.request
                    self.assertEqual(api.post(http.origin+"/api/review", data={},
                        headers={"Origin":"http://example.invalid"}).status, 403)
                    self.assertEqual(api.get(http.origin+"/acceptance.json").status, 404)
                    url = http.origin+http.review.shots[0]["clips"][0]["video"]
                    self.assertEqual(api.get(url, headers={"Range":"bytes=0-15"}).status, 206)
                finally:
                    browser.close()
                    http.shutdown()
                    thread.join()

    def test_two_reviewers_see_latest_and_reject_stale_edits(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = fixture(Path(tmp))
            reviewer, other = Review(root), Review(root)
            uid = next(iter(reviewer.clips))
            patch = dict(id=uid, scores={}, comments={}, defects=[DEFECTS[0]], revision=0)
            reviewer.record(patch)
            self.assertEqual(other.snapshot()["shots"][0]["clips"][0]["review"]["status"], "fail")
            with self.assertRaises(Conflict):
                other.record(patch)

    def test_malformed_clip_does_not_block_other_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = fixture(Path(tmp))
            broken = root/("b"*32)/"result.mp4"
            broken.write_bytes(b"broken")
            data = read(root/"acceptance.json")
            data["attempts"]["1.video"][0]["sha256"] = checksum(broken)
            save(root/"acceptance.json", data)
            shot = Review(root).snapshot()["shots"][0]
            self.assertFalse(shot["pairs"][0]["valid"])
            self.assertEqual(shot["clips"][0]["automatic"]["原片检查"], "未通过")
            self.assertEqual(len(shot["clips"][1]["frames"]), 5)

    def test_motion_substring_does_not_verify_inference_prompt(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = fixture(Path(tmp))
            save(root/("c"*32)/"report.json", dict(status="success", model="h3", source_run="a"*32,
                 prompt="远景。日出，雾散后意外出现人物"))
            shot = Review(root).snapshot()["shots"][0]
            self.assertFalse(shot["pairs"][0]["valid"])
