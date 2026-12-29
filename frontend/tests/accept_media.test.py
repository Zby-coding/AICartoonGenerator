"""Exercise the production renderer and independently decode its output, without a GPU."""
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest

from PIL import Image

from accept_media import inspect_export, inspect_source, MediaError, check_pictures
from p22_evidence import check_take
from manai.media import convert, sync_args
from manai.sequence import caption_image, export_cut


class ExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cache = Path(__file__).resolve().parents[1] / ".cache"
        cache.mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=cache)
        cls.addClassCleanup(tmp.cleanup)
        root = Path(tmp.name)
        board = "c" * 32
        Image.new("RGB", (128, 128), "white").save(root / "board.png")
        jobs = SimpleNamespace(lock=threading.Lock(), result=lambda key: root / "board.png",
                               jobs={board: dict(kind="board", status="success", request={"ratio": 2})})
        cls.shots = [dict(board=board, caption=text, seconds=seconds) for text, seconds in
                     [("列车从一号站台出发。", 2), ("列车从二号站台出发。", 3), ("", 2)]]
        cls.movie = export_cut(jobs, dict(ratio=2, shots=cls.shots), root)

    def test_source_duration_damage_and_black_frame(self):
        with tempfile.TemporaryDirectory(dir=self.movie.parent) as tmp:
            path = Path(tmp)/"take.mp4"
            def render(frames, effect="null"):
                convert("-y", "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=24",
                        "-vf", effect, "-frames:v", str(frames), "-c:v", "libx264", str(path))

            render(120)
            self.assertEqual(inspect_source(path)["frames"], 120)
            dropped = Path(tmp)/"dropped.mp4"
            convert("-i", str(path), "-vf", "select='not(eq(n,54))'", *sync_args(),
                    "-c:v", "libx264", str(dropped))
            with self.assertRaisesRegex(MediaError, "时间戳") as gap:
                inspect_source(dropped)
            self.assertEqual(gap.exception.details["frame"], 54)
            self.assertEqual(gap.exception.details["delta"], 1)
            render(119)
            with self.assertRaisesRegex(MediaError, "时长|帧数"):
                inspect_source(path)
            render(120, "drawbox=color=black:t=fill:enable='eq(n,45)'")
            with self.assertRaisesRegex(MediaError, "黑屏") as error:
                inspect_source(path)
            self.assertEqual(error.exception.details["frame"], 45)
            path.write_bytes(path.read_bytes()[:128])
            with self.assertRaisesRegex(MediaError, "损坏"):
                inspect_source(path)

    def test_standard_sizes_durations_and_safe_area(self):
        with tempfile.TemporaryDirectory(dir=self.movie.parent) as tmp:
            for ratio, total, size in [(0, 30, "1280x720"), (1, 10, "720x1280"), (2, 10, "900x900")]:
                with self.subTest(ratio=ratio):
                    path = Path(tmp)/f"{ratio}.mp4"
                    shots = [dict(board="a"*32, caption="站台", seconds=5) for _ in range(total//5)]
                    caption = Path(tmp)/f"{ratio}.png"
                    caption_image("站台", tuple(map(int, size.split("x"))), caption)
                    convert("-f", "lavfi", "-i", f"color=blue:s={size}:r=24:d={total}",
                            "-i", str(caption), "-filter_complex", "overlay", "-c:v", "libx264",
                            "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(path))
                    report = inspect_export(path, shots, ratio, standard=True)
                    self.assertEqual(report["frames"], total*24)
                    self.assertEqual(report["captions"][0]["start_delta"], 0)
                    with self.assertRaisesRegex(MediaError, "时长"):
                        inspect_export(path, shots[:-1], ratio, standard=True)
                    with self.assertRaisesRegex(MediaError, "中文"):
                        inspect_export(path, [dict(s,caption="abc") for s in shots], ratio, standard=True)
                    with self.assertRaisesRegex(MediaError, "安全"):
                        inspect_export(path, [dict(s,caption="字\n"*39) for s in shots], ratio, standard=True)
            outside = Path(tmp)/"outside.mp4"
            convert("-i", str(path), "-vf", "scroll=vertical=0:vpos=0.93",
                    "-c:v", "libx264", "-preset", "ultrafast", str(outside))
            with self.assertRaisesRegex(MediaError, "字幕"):
                inspect_export(outside, shots, ratio, standard=True)

    def test_caption_boundary_one_frame_both_directions(self):
        for delta in (-2, -1, 1, 2):
            with self.subTest(delta=delta):
                path = self.movie.with_name(f"shift{delta}.mp4")
                pad = f"start={delta}:start_mode=clone" if delta>0 else f"stop={-delta}:stop_mode=clone"
                begin = max(0,-delta)
                convert("-i", str(self.movie), "-vf", f"tpad={pad},trim=start_frame={begin}:end_frame={168+begin},setpts=PTS-STARTPTS",
                        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "16", "-r", "24", str(path))
                if abs(delta)==1:
                    report = inspect_export(path, self.shots, 2)
                    self.assertEqual(report["captions"][0]["end_delta"], delta)
                    self.assertEqual(report["captions"][1]["start_delta"], delta)
                else:
                    with self.assertRaisesRegex(MediaError, "字幕") as exc:
                        inspect_export(path, self.shots, 2)
                    self.assertEqual(exc.exception.details["delta"], delta)

    def test_selected_take_cut_in_point_and_tail(self):
        with tempfile.TemporaryDirectory(dir=self.movie.parent) as tmp:
            root = Path(tmp)
            board, clip, other = ("b"*32, "a"*32, "d"*32)
            for uid in (board, clip, other):
                (root/uid).mkdir()
            Image.new("RGB", (128,128), "white").save(root/board/"result.png")
            for uid, image in [(clip,"testsrc2"), (other,"color=blue")]:
                source = image+(":" if "=" in image else "=")+"size=320x180:rate=24:duration=5"
                convert("-f", "lavfi", "-i",source, "-c:v","libx264",str(root/uid/"result.mp4"))
            jobs = SimpleNamespace(lock=threading.Lock(),
                    result=lambda key: root/key/("result.png" if key==board else "result.mp4"),
                    jobs={board:dict(kind="board", status="success",request={"ratio":2}),
                          clip:dict(kind="video", status="success",request={"board":board})})
            first = dict(board=board,clip=clip,caption="前",seconds=3,offset=.5)
            last = dict(board=board,clip=clip,caption="后",seconds=6,tail="loop")
            path = export_cut(jobs, dict(ratio=2, shots=[first,last]), root)
            self.assertLess(check_pictures(path,[first,last],2), 3.)
            for shot in [dict(last,clip=other), dict(last,tail="hold"), dict(last,clip=None)]:
                with self.assertRaisesRegex(MediaError, "画面") as exc:
                    check_pictures(path,[first,shot],2)
                self.assertEqual(exc.exception.details["shot"],2)
                self.assertGreaterEqual(exc.exception.details["frame"],72)
            with self.assertRaisesRegex(MediaError, "画面") as exc:
                check_pictures(path,[dict(first,offset=0),last],2)
            self.assertEqual(exc.exception.details["shot"],1)

    def test_repeated_neighbor_cannot_hide_a_dropped_frame_in_local_motion(self):
        with tempfile.TemporaryDirectory(dir=self.movie.parent) as tmp:
            root, clip = Path(tmp), "a"*32
            (root/clip).mkdir()
            source = root/clip/"result.mp4"
            convert("-f", "lavfi", "-i", "color=gray:s=1440x900:r=24:d=5,"
                    "drawbox=x=680:y=300:w=40:h=40:c=white:t=fill,crop=900:900:x=4*n:y=0",
                    "-c:v", "libx264", str(source))
            for neighbor in (39, 41):
                path = root/f"repeat-{neighbor}.mp4"
                convert("-i", str(source), "-filter_complex",
                        f"[0:v][0:v]freezeframes=first=40:last=40:replace={neighbor}",
                        "-c:v", "libx264", str(path))
                self.assertEqual(inspect_source(path)["frames"], 120)
                with self.subTest(neighbor=neighbor), self.assertRaisesRegex(MediaError, "画面") as error:
                    check_pictures(path, [dict(clip=clip, seconds=5)], 2)
                self.assertEqual(error.exception.details["frame"], 40)
            held = root/"hold.mp4"
            convert("-i", str(source), "-vf", "tpad=stop_mode=clone:stop_duration=1",
                    "-c:v", "libx264", str(held))
            self.assertLess(check_pictures(held, [dict(clip=clip, seconds=6, tail="hold")], 2), 3.)

    def test_reports_both_boundaries_when_two_shots_are_out_of_sync(self):
        first, second, blank = self.shots
        shifted = [dict(first, seconds=3), second, dict(blank, seconds=1)]
        issues = []
        info = inspect_export(self.movie, shifted, 2, issues=issues)
        self.assertEqual([i["delta"] for i in issues], [-24, -24])
        self.assertEqual([i["frame"] for i in issues], [48, 120])
        self.assertEqual(info["captions"][1]["end_delta"], -24)

    def test_real_export(self):
        result = inspect_export(self.movie, self.shots, 2)
        self.assertEqual(json.loads(json.dumps(result))["frames"], 168)
        self.assertEqual([s["end_frame"] for s in result["captions"]], [48, 120, 168])

    def test_preflight_is_not_inference(self):
        for model in ("wan", "h3"):
            with self.subTest(model=model), self.assertRaisesRegex(ValueError, "预检"):
                check_take(self.movie.parent, dict(id="x", request=dict(model=model)),
                           dict(status="checked", model=model))

    def test_caption_cut_and_missing_caption(self):
        first, second, blank = self.shots
        for wrong, frame in [
            ([dict(first, seconds=3), dict(second, seconds=2), blank], 48),
            ([first, second, first], 120),
            ([blank, second, blank], 0),
        ]:
            with self.subTest(frame=frame), self.assertRaisesRegex(ValueError, f"字幕.*帧 {frame}"):
                inspect_export(self.movie, wrong, 2)

    def test_size_duration_and_audio(self):
        with self.assertRaisesRegex(ValueError, "尺寸"):
            inspect_export(self.movie, self.shots, 1)
        with self.assertRaisesRegex(ValueError, "时长"):
            inspect_export(self.movie, self.shots[:2], 2)
        audible = self.movie.with_name("audio.mp4")
        convert("-i", str(self.movie), "-f", "lavfi", "-i", "anullsrc=d=7",
                "-c:v", "copy", "-c:a", "aac", str(audible))
        with self.assertRaisesRegex(ValueError, "音轨"):
            inspect_export(audible, self.shots, 2)

    def test_shifted_timestamps_with_correct_duration(self):
        shifted = self.movie.with_name("shifted.mp4")
        convert("-itsoffset", "1", "-i", str(self.movie), "-c", "copy", "-copyts", str(shifted))
        with self.assertRaisesRegex(ValueError, "时间戳.*帧 0"):
            inspect_export(shifted, self.shots, 2)


if __name__ == "__main__":
    unittest.main()
