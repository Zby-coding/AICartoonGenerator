import asyncio
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

import numpy as np

from backend.manai.local_images import Conflict, ImageQueue, validate_video
from backend.manai.local_video import canvas, render, stage
from backend.manai.media import convert, encode, encode_frames, ffmpeg
from backend.manai.pipeline import save


class VideoTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.board = self.root / uuid4().hex
        self.board.mkdir()
        self.request = dict(id=uuid4().hex, kind="video", board=self.board.name,
                            model="wan", motion="风吹动树叶")

    def queue(self, ratio=0):
        save(self.board / "job.json", dict(id=self.board.name, kind="board", status="success",
                                           request=dict(ratio=ratio)))
        (self.board / "result.png").touch()
        return ImageQueue(self.root)

    def test_sizes_steps_and_recovery(self):
        for ratio, draft, wan, h3 in [(0, (640, 352), (1280, 704), (1344, 768)),
                                      (1, (352, 640), (704, 1280), (768, 1344)),
                                      (2, (480, 480), (928, 928), (768, 768))]:
            self.queue(ratio)
            for name, size in [("draft", draft), ("wan", wan), ("h3", h3)]:
                self.assertEqual(canvas(self.board, name), size)
        queue = self.queue()
        for model in ("wan", "h3"):
            req = dict(self.request, model=model, id=uuid4().hex)
            self.assertEqual(queue.submit(req, video=True)["total"], 20)
        draft = dict(self.request, profile="draft")
        job = queue.submit(draft, video=True)
        self.assertEqual(job["total"], 12)
        restored = ImageQueue(self.root)
        self.assertEqual(restored.submit(draft, video=True), job)
        with self.assertRaises(Conflict):
            restored.submit(self.request, video=True)
        self.assertEqual(restored.cancel(job["id"])["status"], "cancelled")
        self.assertEqual(ImageQueue(self.root).get(job["id"])["status"], "cancelled")

    def test_refuse_untrusted_overrides(self):
        for patch in [dict(profile="draft", model="h3"), dict(profile=None), dict(profile=[]),
                      dict(profile="fast"), dict(steps=0), dict(width=1024), dict(motion="  ")]:
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                validate_video(dict(self.request, **patch))
        with self.assertRaises(Conflict):
            self.queue().submit(dict(self.request, board=uuid4().hex), video=True)
        queue = self.queue()
        queue.update(self.board.name, status="failed")
        with self.assertRaises(Conflict):
            queue.submit(self.request, video=True)

    def test_progress_uses_the_jobs_actual_total(self):
        for total in (12, 20):
            for step, phase in [(1, "采样"), (total, "解码视频")]:
                report = dict(stages=dict(video=dict(sampling=dict(step=step, total=total))))
                self.assertEqual(stage(report), dict(step=step, phase=phase))
                self.assertEqual(stage(dict(report, phase="encoding"))["phase"], "封装视频")

    def test_cancelled_worker_leaves_next_shot_runnable(self):
        jobs = self.queue()
        first = jobs.submit(dict(self.request, profile="draft"), video=True)["id"]
        second = jobs.submit(dict(self.request, id=uuid4().hex), video=True)["id"]
        finished = asyncio.Event()

        class Renderer:
            async def generate(renderer, job, progress):
                if job["id"] == first:
                    jobs.cancel(first)
                    self.assertTrue(progress(step=1))
                    return None
                output = jobs.root / second / "shot.mp4"
                output.write_bytes(b"test")
                return output

            def release(self):
                finished.set()

        async def run():
            worker = asyncio.create_task(jobs.consume(Renderer()))
            await asyncio.wait_for(finished.wait(), 3)
            worker.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await worker

        asyncio.run(run())
        self.assertEqual(jobs.get(first)["status"], "cancelled")
        self.assertFalse(jobs.result(first).exists())
        self.assertEqual(jobs.get(second)["status"], "success")

    @unittest.skipUnless(sys.platform == "win32", "Windows locks open MP4 files")
    def test_cancel_during_ffmpeg_releases_scratch_directory(self):
        spawn = asyncio.create_subprocess_exec
        opened = False

        async def worker(*args, **kwargs):
            target = self.root / args[-1] / "shot.partial.mp4"
            return await spawn(sys.executable, "-c", "import subprocess,sys; subprocess.run(sys.argv[1:],check=True)",
                               ffmpeg(), "-v", "error", "-re", "-f", "lavfi", "-i", "testsrc2=s=64x48:d=5",
                               "-c:v", "libx264", str(target), **kwargs)

        def cancel_when_open(**values):
            nonlocal opened
            opened = any(self.root.glob("*/shot.partial.mp4"))
            return opened

        with patch("asyncio.create_subprocess_exec", worker):
            result = asyncio.run(render(self.root, self.root, self.request, cancel_when_open))
        self.assertTrue(opened)
        self.assertIsNone(result)
        self.assertFalse(list(self.root.glob("tmp*")))

    def test_direct_encoding_matches_png_and_rejects_incomplete_or_static_frames(self):
        from PIL import Image
        output = self.root / "shot.mp4"
        frames = np.linspace(-0.1, 1.1, 120, dtype=np.float32)[:, None, None, None]
        frames = np.broadcast_to(frames, (120, 48, 64, 3))
        for i, frame in enumerate(frames):
            Image.fromarray(np.clip(frame * 255, 0, 255).astype(np.uint8)).save(self.root / f"{i:03d}.png")
        ref = self.root / "ref.mp4"
        self.assertEqual(encode(self.root, ref, 64, 48), encode_frames(frames, output, 64, 48))
        def decoded(path):
            return convert("-i", str(path), "-pix_fmt", "rgb24", "-f", "rawvideo", "-")
        self.assertEqual(decoded(ref), decoded(output))
        self.assertEqual(len(decoded(output)), 120 * 64 * 48 * 3)
        good = output.read_bytes()
        with patch("backend.manai.media.convert", side_effect=OSError("encoder failed")):
            with self.assertRaises(OSError):
                encode_frames(frames, output, 64, 48)
        self.assertEqual(output.read_bytes(), good)
        for invalid in [frames[:-1], frames[:, :, :-1], np.zeros_like(frames)]:
            with self.assertRaises(ValueError):
                encode_frames(invalid, output, 64, 48)
            self.assertEqual(output.read_bytes(), good)
            self.assertFalse(output.with_suffix(".partial.mp4").exists())

    def test_priority_survives_restart_and_never_restarts_an_active_shot(self):
        jobs = self.queue()
        keys = [jobs.submit(dict(self.request,id=uuid4().hex),video=True)['id'] for _ in range(4)]
        jobs.prioritize(keys[2])
        jobs.prioritize(keys[2])
        jobs.cancel(keys[3])
        with self.assertRaises(Conflict):
            jobs.prioritize(keys[3])
        jobs = ImageQueue(self.root)
        order = []
        finished = asyncio.Event()

        class Renderer:
            async def generate(renderer, job, progress):
                order.append(job['id'])
                if len(order) == 1:
                    with self.assertRaises(Conflict):
                        jobs.prioritize(job['id'])
                    jobs.prioritize(keys[1])
                output = self.root / job['id'] / 'fixture'
                output.write_bytes(b'clip')
                return output

            def release(renderer):
                finished.set()

        async def run():
            worker = asyncio.create_task(jobs.consume(Renderer()))
            await asyncio.wait_for(finished.wait(), 4)
            worker.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await worker

        asyncio.run(run())
        self.assertEqual(order,[keys[2],keys[1],keys[0]])
        self.assertEqual(jobs.get(keys[3])['status'],'cancelled')
        self.assertTrue(all(jobs.get(key)['status']=='success' for key in keys[:3]))
