from contextlib import contextmanager
import json
import tempfile
import unittest
from pathlib import Path

from local_ui import host
from video_ui import Renderer as FixtureRenderer
from PIL import Image
from manai.media import convert
from p22_batch import create, status, execute


class Renderer(FixtureRenderer):
    async def generate(self, job, progress):
        out = await super().generate(job, progress)
        req = job["request"]
        if req["kind"] in ("character", "board"):
            size = (640, 640) if req["kind"] == "character" else (576, 1024)
            Image.new("RGB", size, "blue").save(out, format="PNG")
        if req["kind"] == "video":
            size = "768x1344" if req["model"] == "h3" else "704x1280"
            convert("-y", "-f", "lavfi", "-i", f"color=blue:s={size}:r=24:d=5",
                    "-c:v", "libx264", "-preset", "ultrafast", "-f", "mp4", str(out))
        return out


class BatchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.runs = Path(tmp.name)
        self.config = dict(story="雨后。天晴。", character="旅人", style="film", ratio="9:16",
                           model="wan", shots=[dict(prompt="雨停"), dict(prompt="云开", model="h3")],
                           select=[2])

    def test_validate_before_creating_a_run(self):
        for key, value in [("story", "  "), ("ratio", "4:3"), ("model", "other"),
                           ("style", "unknown"), ("select", [3]), ("select", [1, 1]),
                           ("select", [True]), ("shots", [dict(prompt="x", model="bad")])]:
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, key):
                create(self.runs, {**self.config, key: value})
        self.assertEqual(list(self.runs.iterdir()), [])
        first, second = [create(self.runs, self.config) for _ in range(2)]
        self.assertNotEqual(first, second)
        for root in (first, second):
            report = status(root)
            self.assertEqual(report["config"], self.config)
            self.assertEqual(report["plan"], ["character", "2.board", "2.motion", "2.video", "2.adopt", "export"])
            self.assertEqual(report["status"], "planned")

    def test_run_isolated_service_and_read_only_completion(self):
        root = create(self.runs, self.config)
        renderer = Renderer(root)
        execute(root, service=lambda path: host(path, renderer=renderer))
        report = status(root)
        self.assertEqual(report["status"], "complete")
        self.assertEqual([r["kind"] for r in renderer.requests], ["character", "board", "motion", "video"])
        self.assertEqual(renderer.requests[1]["ratio"], 1)
        self.assertEqual(renderer.requests[-1]["model"], "h3")
        records = report["attempts"]
        self.assertEqual(records["2.adopt"][0]["request"]["clip"], renderer.requests[-1]["id"])
        self.assertTrue((root/records["export"][0]["file"]).is_file())
        before = {p: p.stat().st_mtime_ns for p in root.rglob("*")}
        with self.assertRaisesRegex(ValueError, "只读"):
            execute(root)
        self.assertEqual(before, {p: p.stat().st_mtime_ns for p in root.rglob("*")})

    def test_legacy_report_is_read_only(self):
        report = self.runs/"acceptance.json"
        report.write_text('{"status":"pass","jobs":[]}', encoding="utf8")
        self.assertEqual(status(self.runs)["status"], "pass")
        with self.assertRaisesRegex(ValueError, "只读"):
            execute(self.runs)
        self.assertEqual(report.read_bytes(), b'{"status":"pass","jobs":[]}')

    def test_retry_one_shot_after_restart_keeps_other_versions(self):
        root = create(self.runs, {**self.config, "select": [1, 2]})

        class FailSecondVideo(Renderer):
            async def generate(self, job, progress):
                if job["request"].get("model") == "h3" and not self.failed:
                    self.failed = True
                    raise ValueError("模拟中断")
                return await super().generate(job, progress)

        renderer = FailSecondVideo(root)
        renderer.failed = False
        def run(**options):
            execute(root, service=lambda path: host(path, renderer=renderer), **options)

        with self.assertRaisesRegex(RuntimeError, "模拟中断"):
            run()
        failed = status(root)
        self.assertEqual(failed["next"]["2.video"], "retry")
        self.assertEqual(failed["attempts"]["2.video"][0]["status"], "failed")
        renderer.requests.clear()
        run(retry=2)
        after = status(root)
        self.assertEqual(after["status"], "complete")
        self.assertEqual([r["kind"] for r in renderer.requests], ["video"])
        for key in ("character", "1.board", "1.motion", "1.video", "1.adopt", "2.board", "2.motion"):
            self.assertEqual(after["attempts"][key], failed["attempts"][key])
        self.assertEqual(after["errors"], failed["errors"])
        self.assertEqual(after["retries"]["2.video"], 1)

    def test_exclusive_owner_and_project_binding(self):
        root = create(self.runs, self.config)
        other = create(self.runs, self.config)

        @contextmanager
        def concurrent(path):
            self.assertTrue(status(path)["active"])
            with self.assertRaisesRegex(ValueError, "占用"):
                execute(path, service=lambda _: self.fail("second server"))
            raise RuntimeError("服务中断")
            yield

        with self.assertRaisesRegex(RuntimeError, "服务中断"):
            execute(root, service=concurrent)
        (root/"acceptance.json").write_bytes((other/"acceptance.json").read_bytes())
        with self.assertRaisesRegex(ValueError, "项目"):
            execute(root, service=lambda _: self.fail("foreign batch"))

    def unfinished(self):
        root = create(self.runs, self.config)
        renderer = Renderer(root)

        @contextmanager
        def interrupted(path):
            with host(path, renderer=renderer) as url:
                yield url
            raise RuntimeError("关闭时中断")

        with self.assertRaisesRegex(RuntimeError, "关闭时中断"):
            execute(root, service=interrupted)
        renderer.requests.clear()
        return root, renderer

    def test_recover_all_checkpoint_boundaries_without_repeating_work(self):
        root, renderer = self.unfinished()
        original = json.loads((root/"acceptance.json").read_text("utf8"))
        for key in original["plan"]:
            item = original["attempts"][key][-1]
            sha = item.pop("sha256")
            item["status"] = "running"
            (root/"acceptance.json").write_text(json.dumps(original), encoding="utf8")
            self.assertEqual(status(root)["next"][key], "recover")
            item.update(status="success", sha256=sha)
        execute(root, service=lambda path: host(path, renderer=renderer))
        self.assertEqual(renderer.requests, [])
        self.assertEqual(status(root)["status"], "complete")

    def test_reject_wrong_board_and_repair_missing_motion_and_corrupt_video(self):
        root, renderer = self.unfinished()
        records = status(root)["attempts"]
        take = records["2.video"][0]
        path = root/take["id"]/"job.json"
        saved = path.read_bytes()
        job = json.loads(saved)
        job["request"]["board"] = "f"*32
        path.write_text(json.dumps(job), encoding="utf8")
        with self.assertRaisesRegex(ValueError, "来源"):
            execute(root, service=lambda _: self.fail("wrong reference"))
        path.write_bytes(saved)
        (root/take["file"]).write_bytes(b"damaged")
        self.assertEqual(status(root)["next"]["2.video"], "retry")
        (root/records["2.motion"][0]["file"]).unlink()
        execute(root, retry=2, service=lambda path: host(path, renderer=renderer))
        self.assertEqual([req["kind"] for req in renderer.requests], ["motion", "video"])
        after = status(root)
        self.assertEqual(after["next"]["export"], "keep")
        self.assertEqual(after["attempts"]["2.video"][0], take)
        self.assertEqual(after["retries"]["2.adopt"], 1)
        self.assertEqual(after["retries"]["export"], 1)
        self.assertEqual(after["attempts"]["2.board"], records["2.board"])

    def test_queued_video_rejoins_after_restart_and_running_job_is_interrupted(self):
        root, renderer = self.unfinished()
        item = status(root)["attempts"]["2.video"][0]
        path = root/item["id"]/"job.json"
        job = json.loads(path.read_bytes())
        job["status"] = "queued"
        path.write_text(json.dumps(job), encoding="utf8")
        with self.assertRaisesRegex(ValueError, "覆盖"):
            execute(root, service=lambda _: self.fail("must protect completed version"))
        report = json.loads((root/"acceptance.json").read_bytes())
        pending = report["attempts"]["2.video"][0]
        pending.pop("sha256")
        pending["status"] = "running"
        (root/item["file"]).unlink()
        for key in ("2.adopt", "export"):
            (root/report["attempts"][key][0]["file"]).unlink()
            report["attempts"][key].clear()
        (root/"acceptance.json").write_text(json.dumps(report), encoding="utf8")
        for state, action in [("running", "interrupted"), ("queued", "queued")]:
            job["status"] = state
            path.write_text(json.dumps(job), encoding="utf8")
            self.assertEqual(status(root)["next"]["2.video"], action)
        execute(root, service=lambda path: host(path, renderer=renderer))
        self.assertEqual(len(renderer.requests), 1)
        self.assertEqual(renderer.requests[0]["id"], item["id"])
        self.assertEqual(status(root)["retries"]["2.video"], 0)

    def test_unsealed_output_must_match_queue_and_decode_to_the_end(self):
        root, renderer = self.unfinished()
        report = json.loads((root/"acceptance.json").read_bytes())
        for key in ("2.motion", "export"):
            item = report["attempts"][key][0]
            checksum = item.pop("sha256")
            item["status"] = "running"
            (root/"acceptance.json").write_text(json.dumps(report), encoding="utf8")
            path = root/item["file"]
            original = path.read_bytes()
            path.write_bytes(b"other motion" if key == "2.motion" else renderer.movie.read_bytes())
            self.assertEqual(status(root)["next"][key], "retry")
            path.write_bytes(original)
            item.update(status="success", sha256=checksum)
        report["status"] = "complete"
        (root/"acceptance.json").write_text(json.dumps(report), encoding="utf8")
        path.write_bytes(b"broken")
        self.assertEqual(status(root)["next"]["export"], "read-only")
