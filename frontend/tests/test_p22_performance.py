import json
import tempfile
import unittest
from pathlib import Path

from p22_performance import diagnose


class PerformanceTests(unittest.TestCase):
    def test_comparison_retries_are_counted_within_shot_and_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            attempts = [dict(id=f"{i:032x}", request=dict(kind="video", model=model), reason=reason)
                        for i, (model, reason) in enumerate([("wan", None), ("h3", "comparison"), ("h3", "retry")])]
            rows = diagnose(Path(tmp), dict(attempts={"5.video":attempts}))["tasks"]
            self.assertEqual([row["attempt"] for row in rows], [1, 2, 3])
            self.assertEqual([row["retry"] for row in rows], [0, 0, 1])

    def test_attempts_thresholds_failures_and_missing_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            attempts = {}
            for i, (shot, model, seconds, state) in enumerate([
                (1, "wan", 1500, "success"), (2, "h3", 3601, "failed"),
                (2, "h3", 3600, "success"), (3, "wan", 1501, "cancelled")]):
                uid = f"{i:032x}"
                (root/uid).mkdir()
                request = dict(model=model, kind="video")
                job = dict(status=state, request=request, seconds=seconds, id=uid,
                           performance=dict(queue_s=2, sampling_s=900, peak_gpu_mib=123))
                if state == "failed":
                    job["error"] = "CUDA out of memory"
                    job["phase"] = "采样"
                (root/uid/"job.json").write_text(json.dumps(job))
                attempts.setdefault(f"{shot}.video", []).append(dict(id=uid, request=request))
            report = diagnose(root, dict(attempts=attempts, errors=[]))
            rows = report["tasks"]
            self.assertEqual([r["over_target"] for r in rows], [False, True, False, True])
            self.assertEqual(rows[1]["total_s"], 3603)
            self.assertIn("采样", rows[1]["analysis"])
            self.assertEqual(rows[2]["retry"], 1)
            self.assertIsNone(rows[2]["min_available_mib"])
            self.assertEqual(report["incidents"]["oom"], 1)
            self.assertEqual(rows[3]["status"], "cancelled")
            self.assertEqual(rows[0]["peak_gpu_mib"], 123)

    def test_custom_queue_publishes_real_measurements(self):
        from test_p22_batch import Renderer, host, create, execute
        with tempfile.TemporaryDirectory() as tmp:
            root = create(Path(tmp), dict(story="雨后。", character="旅人", style="film",
                          ratio="9:16", model="wan", shots=[dict(prompt="云开")], select=[1]))
            execute(root, service=lambda path: host(path, renderer=Renderer(path)))
            report = json.loads((root/"performance.json").read_bytes())
            video = next(row for row in report["tasks"] if row["stage"] == "video")
            self.assertGreater(video["sampling_s"], 0)
            self.assertGreaterEqual(video["queue_s"], 0)
            self.assertGreater(video["disk_bytes"], 0)
            self.assertGreaterEqual(video["total_s"], video["execution_s"])
            self.assertIsNone(video["packing_s"])
            job = json.loads((root/video["id"]/"job.json").read_bytes())
            self.assertEqual(len(job["sha256"]), 64)
            (root/video["id"]/"result.mp4").write_bytes(b"changed")
            current = diagnose(root, json.loads((root/"acceptance.json").read_bytes()))
            self.assertEqual(current["incidents"]["lost_assets"], 1)
            self.assertEqual(report["incidents"], dict(oom=0, crashes=0, duplicates=0, lost_assets=0))

    def test_cancelled_while_queued_and_failed_during_sampling(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            attempts = {}
            for i, state in enumerate(("cancelled", "failed", "success"), 1):
                uid = f"{i:032x}"
                (root/uid).mkdir()
                job = dict(status=state, performance=dict(queue_s=13), phase="采样")
                if state == "failed":
                    job["error"] = "interrupted"
                (root/uid/"job.json").write_text(json.dumps(job))
                (root/uid/"report.json").write_text('{"phase":"initializing"}')
                attempts[f"{i}.video"] = [dict(id=uid, request=dict(kind="video", model="wan"),
                                                elapsed_s=1700, file=uid+"/result.mp4")]
            report = diagnose(root, dict(attempts=attempts))
            first, second, _ = report["tasks"]
            self.assertIsNone(first["execution_s"])
            self.assertEqual(first["total_s"], 13)
            self.assertIsNone(first["over_target"])
            self.assertEqual(second["failure_phase"], "采样")
            self.assertEqual(report["incidents"]["lost_assets"], 1)
