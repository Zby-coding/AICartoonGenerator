"""Real production UI and HTTP queue, fixture inference only."""
import json
from contextlib import contextmanager
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from local_ui import host
from video_ui import Renderer
from p22_studio import interrupted_video, run
from p22_media import audit
from manai.pipeline import read, save


class StudioTests(unittest.TestCase):
    def test_resume_preserves_received_ids_and_follows_one_interrupted_retry(self):
        request = dict(kind="video", board="a"*32, motion="缓缓抬头", model="wan")
        uid = "b"*32
        original = dict(request, id=uid, status="submitting", seconds=5)
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            retries = {}
            def restore():
                return interrupted_video(root, original, request, retries, set())
            self.assertEqual(restore(), original)
            (root/uid).mkdir()
            job = dict(id=uid, request=dict(request, id=uid), kind="video", status="queued")
            save(root/uid/"job.json", job)
            self.assertEqual(restore(), dict(original, status="queued"))
            self.assertFalse(retries)
            save(root/uid/"job.json", dict(job, status="running"))
            replacement = restore()
            self.assertNotEqual(replacement["id"], uid)
            self.assertEqual(restore(), replacement)
            self.assertEqual(retries, {uid:replacement["id"]})
            save(root/uid/"job.json", dict(job, request=dict(job["request"], motion="错误动作")))
            with self.assertRaises(ValueError):
                restore()

    def test_interrupted_episode_reuses_completed_shots_and_only_retries_failed_one(self):
        config = dict(story="清晨。", character="旅人", ratio="16:9", style="film",
                      model="wan", select=[1, 2], shots=[dict(prompt="渡口"), dict(prompt="山脚")])
        videos = []

        class Interrupt(Renderer):
            async def generate(self, job, progress):
                if job["kind"] == "video":
                    videos.append(job["request"])
                    if len(videos) == 2:
                        raise RuntimeError("模拟第二个任务中断")
                return await super().generate(job, progress)

        def service(root):
            return host(root, renderer=Interrupt(root))

        with TemporaryDirectory() as tmp:
            runs = Path(tmp)
            root = run(runs, config, service=service, prepare=True)
            with self.assertRaises(RuntimeError):
                run(runs, config, service=service, produce=root.name)
            failed = read(root/"acceptance.json")
            self.assertEqual(len(videos), 2)
            self.assertFalse((root/"completed-1.json").exists())
            first = root/videos[0]["id"]/"result.mp4"
            saved = first.read_bytes()
            first.write_bytes(saved[:80])
            with self.assertRaisesRegex(ValueError, "原片"):
                run(runs, config, service=service, produce=root.name)
            self.assertEqual(read(root/"acceptance.json"), failed)
            self.assertEqual(len(videos), 2)
            first.write_bytes(saved)
            run(runs, config, service=service, produce=root.name)
            result = read(root/"acceptance.json")
            self.assertEqual(result["status"], "complete")
            self.assertEqual(len(videos), 3)
            self.assertNotEqual(videos[2]["id"], videos[1]["id"])
            self.assertEqual(videos[2], dict(videos[1], id=videos[2]["id"]))
            self.assertEqual({s["takes"][0] for s in result["shots"].values()}, {videos[i]["id"] for i in (0,2)})
            self.assertEqual(first.read_bytes(), saved)
            self.assertEqual(read(root/result["recoveries"][0]["file"]), failed)
            self.assertEqual(result["submissions"], failed["submissions"])
            self.assertFalse(result["duplicates"])
            self.assertEqual(sorted(i["status"] for key, items in result["attempts"].items()
                                    if key.endswith(".video") for i in items), ["failed", "success", "success"])

    def test_dead_inference_service_ends_wait_and_records_exit(self):
        @contextmanager
        def crashed(root):
            with host(root, renderer=Renderer(root)) as url:
                with subprocess.Popen([sys.executable, "-B", "-c", "raise SystemExit(31)"]) as proc:
                    proc.wait(timeout=10)
                    yield proc, url

        with TemporaryDirectory() as tmp:
            runs = Path(tmp)
            config = dict(story="清晨。", character="旅人", ratio="16:9", style="film",
                          model="wan", select=[1], shots=[dict(prompt="天亮")])
            with self.assertRaisesRegex(ChildProcessError, "31"):
                run(runs, config, service=crashed, prepare=True)
            report = read(next(runs.glob("p22-studio-*/acceptance.json")))
            self.assertEqual(report["status"], "failed")
            self.assertEqual(report["crashes"], ["design"])
            self.assertIn("31", report["errors"][0]["error"])

    def test_interrupted_finish_uses_verified_clips_without_resubmitting(self):
        config = dict(story="过桥。", character="少年，灰衣", ratio="16:9", style="film",
                      model="wan", select=[1], shots=[dict(prompt="石桥")])

        @contextmanager
        def disconnect(root):
            with host(root, renderer=Renderer(root)) as url:
                yield url
            raise ConnectionError("生产服务中断")

        with TemporaryDirectory() as tmp:
            runs = Path(tmp)
            def service(root):
                return host(root, renderer=Renderer(root))
            root = run(runs, config, service=service, prepare=True)
            with self.assertRaises(ConnectionError):
                run(runs, config, service=disconnect, produce=root.name)
            failed = read(root/"acceptance.json")
            clip = root/failed["attempts"]["1.video"][0]["file"]
            data = clip.read_bytes()
            clip.write_bytes(data[:256])
            with self.assertRaisesRegex(ValueError, "原片"):
                run(runs, config, service=service, produce=root.name)
            self.assertEqual(read(root/"acceptance.json"), failed)
            clip.write_bytes(data)
            snapshot = root/"completed-1.json"
            state = read(snapshot)
            entry, = [e for e in state["origins"][0]["localStorage"] if e["name"] == "manai.design.v1"]
            saved = entry["value"]
            library = json.loads(saved)
            take = library["list"][0]["shots"][0]["cut"]["takes"][0]
            self.assertEqual(take["elapsed"], read(clip.parent/"job.json")["seconds"])
            take["elapsed"] += 1
            entry["value"] = json.dumps(library)
            save(snapshot, state)
            with self.assertRaisesRegex(ValueError, "原片"):
                run(runs, config, service=service, produce=root.name)
            entry["value"] = saved
            save(snapshot, state)
            run(runs, config, service=service, produce=root.name)
            result = read(root/"acceptance.json")
            self.assertEqual(result["status"], "complete")
            self.assertEqual(result["attempts"]["1.video"], failed["attempts"]["1.video"])
            self.assertEqual(result["submissions"], failed["submissions"])
            self.assertEqual(result["recoveries"][0]["errors"], failed["errors"])
            self.assertFalse(result["duplicates"])

    def test_produce_once_from_prepared_project_and_record_each_selection(self):
        config = dict(story="清晨。", character="少年，白衣", ratio="16:9", style="film",
                      model="wan", select=[1, 2], compare=[2], edits={"1": "看向远方。"},
                      shots=[dict(prompt="河边"), dict(prompt="山顶")])
        with TemporaryDirectory() as tmp:
            def service(root):
                return host(root, renderer=Renderer(root))
            runs = Path(tmp)
            root = run(runs, config, service=service, prepare=True)
            original = read(root/"acceptance.json")
            with self.assertRaises(ValueError):
                run(runs, dict(config, story="中午。"), service=service, produce=root.name)
            self.assertEqual(read(root/"acceptance.json"), original)
            run(runs, config, service=service, produce=root.name)
            result = read(root/"acceptance.json")
            self.assertEqual(result["status"], "complete")
            for key, rows in original["attempts"].items():
                self.assertEqual(result["attempts"][key], rows)
            first, = result["shots"]["1"]["takes"]
            wan, h3 = result["shots"]["2"]["takes"]
            self.assertEqual(result["adoptions"], [
                dict(number=2, version=2, selected=[first,h3]),
                dict(number=2, version=1, selected=[first,wan])])
            alternate = read(root/"anime-adopted.json")
            self.assertNotIn("cut", alternate["shots"][1])
            self.assertEqual(alternate["shots"][1]["otherCut"]["selected"], wan)
            with self.assertRaises(ValueError):
                run(runs, config, service=service, produce=root.name)
            self.assertEqual(read(root/"acceptance.json"), result)

    def test_prepared_project_reopens_both_styles_before_video(self):
        config = dict(title="过河", story="旅人过河。", character="旅人，灰衣", ratio="16:9", style="film",
                      model="wan", select=[1, 2], framing=["特写", "中景"], edits={"2": "沿栈桥向前走。"},
                      shots=[dict(prompt="拿起背包", cue=dict(presence="hands", scene="河岸", prop="背包")),
                             dict(prompt="过桥", cue=dict(presence="back", scene="栈桥", prop="背包"))])
        with TemporaryDirectory() as tmp:
            root = run(Path(tmp), config, service=lambda root: host(root, renderer=Renderer(root)), prepare=True)
            report = read(root/"acceptance.json")
            self.assertEqual(report["status"], "prepared")
            self.assertEqual(report["original_seconds"], [4, 4])
            self.assertEqual(report["submissions"], [])
            film, anime = [read(root/f"{style}-design.json") for style in ("film", "anime")]
            self.assertEqual([s["scale"] for s in film["shots"]], ["特写", "中景"])
            self.assertEqual([s["seconds"] for s in anime["shots"]], [5, 5])
            self.assertEqual(film["shots"][1]["cut"]["motion"], "沿栈桥向前走。")
            self.assertNotIn("character", anime)
            self.assertEqual(anime["shots"][1]["otherJob"], film["shots"][1]["job"])
            self.assertEqual(anime["shots"][1]["cue"]["prop"], "背包")
            self.assertEqual(report["attempts"]["2.motion"][0]["request"]["seconds"], 5)
            state = read(root/"design-state.json")
            item = state["origins"][0]["localStorage"][0]
            library = json.loads(item["value"])
            library["list"][0]["role"] = "不相干的角色"
            item["value"] = json.dumps(library)
            save(root/"design-state.json", state)
            with self.assertRaisesRegex(ValueError, "角色"):
                run(Path(tmp), config, service=lambda root: self.fail("角色不符时不应启动服务"),
                    produce=root.name)
            self.assertEqual(read(root/"acceptance.json"), report)

    def test_edited_motion_modes_compare_and_download(self):
        config = dict(story="雨停。", character="旅人，蓝衣", ratio="1:1", style="anime",
                      model="wan", select=[3, 1, 2], compare=[3, 1, 2], edits={"3": "抬头看窗外。"},
                      shots=[dict(prompt="雨停", caption="雨停了。"), dict(prompt="云开"),
                             dict(prompt="旅人抬头", cue=dict(presence="back", scene="木窗", prop="灯"))])
        with TemporaryDirectory() as tmp:
            def service(root):
                return host(root, renderer=Renderer(root))
            root = run(Path(tmp), config, service=service)
            report = read(root/"acceptance.json")
            self.assertEqual(report["status"], "complete")
            self.assertFalse(report["formal_pass"])
            self.assertEqual([r["mode"] for r in report["submissions"]], ["episode", "single", "multi"])
            self.assertEqual(report["versions"]["3"], [1, 2, 1])
            self.assertEqual(report["export"]["frames"], 360)
            self.assertEqual(report["cut"]["shots"][0]["clip"], report["attempts"]["3.video"][0]["id"])
            self.assertEqual(report["attempts"]["3.video"][1]["request"]["motion"], "抬头看窗外。")
            tasks = read(root/"performance.json")["tasks"]
            self.assertEqual(len(tasks), 14)
            self.assertEqual(sum(row["retry"] for row in tasks), 0)
            self.assertEqual(sum(row["reason"] == "comparison" for row in tasks), 3)
            self.assertTrue((root/"preview.png").is_file())
            result = audit(root, standard=False)
            self.assertEqual(result["status"], "passed", result)
            self.assertEqual(result["exports"][0]["preview"], "verified")
            self.assertEqual(len(result["sources"]), 6)
            report["preview"].reverse()
            save(root/"acceptance.json", report)
            mismatch = audit(root, standard=False)
            self.assertEqual(mismatch["errors"][0]["number"], 3)
            self.assertIn("预览", mismatch["errors"][0]["reason"])

    def test_invalid_edits_do_not_start_service(self):
        with TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "edits"):
                run(Path(tmp), dict(story="雨", character="旅人", ratio="16:9", style="film",
                                    model="wan", select=[1], shots=[dict(prompt="雨")], edits={"2":"转头"}))
            self.assertFalse(list(Path(tmp).iterdir()))

    def test_failure_in_board_queue_preserves_original_numbers(self):
        class Broken(Renderer):
            async def generate(self, job, progress):
                if job["kind"] == "board" and "雨停" in job["request"]["prompt"]:
                    raise ValueError("分镜中断")
                return await super().generate(job, progress)

        with TemporaryDirectory() as tmp:
            config = dict(story="日落。雨停。", character="小舟", ratio="16:9", style="film",
                          model="wan", shots=[dict(prompt="雨停"), dict(prompt="日落")], select=[2, 1])
            with self.assertRaises(RuntimeError):
                run(Path(tmp), config, service=lambda root: host(root, renderer=Broken(root)))
            root = next(Path(tmp).glob("p22-studio-*"))
            rows = read(root/"performance.json")["tasks"]
            boards = {row["shot"]:row for row in rows if row["stage"] == "board"}
            self.assertEqual(set(boards), {1, 2})
            self.assertEqual(boards[1]["status"], "failed")
            self.assertEqual(boards[1]["retry"], 0)
