import multiprocessing
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from backend.manai import batch_lock, pipeline
from backend.manai.comfy import Comfy, GenerationError, Pending
from backend.manai.graphs import settings


def run_service(base, channel, service, lock):
    os.chdir(base)
    sys.path.insert(0, str(base))
    temp = str(base / "tmp")
    os.environ.update(TMPDIR=temp, TEMP=temp, TMP=temp)
    from manai import batch_lock

    with patch.object(batch_lock, "VIDEO_LOCK", lock):
        service(base, channel)


def video_service(base, channel):
    from manai.batch_lock import video_worker
    from manai.comfy import Pending

    channel.send("ready")
    try:
        with video_worker(base):
            channel.send("entered")
            channel.recv()
    except Pending:
        channel.send("pending")


def submit_wan(base, channel):
    from manai.comfy import Cancelled
    from manai.graphs import settings
    from manai.pipeline import generate

    class LocalComfy:
        port = 8189
        client_id = "waiting-client"

        def upload(self, source):
            return source.name

        def submit(self, graph):
            channel.send("entered")
            return "wan"

        def wait(self, prompt_id, timeout):
            channel.send("polling")
            channel.recv()
            raise Cancelled()

    attempt = {"stage": "video", "seed": 42}
    channel.send("ready")
    try:
        generate(LocalComfy(), settings("纸鹤", "anime", 42), base, base / "board.png",
                 attempt, 10, lambda: None)
    except Cancelled:
        pass


class AgentVideoLockTests(unittest.TestCase):
    def setUp(self):
        machine = TemporaryDirectory()
        self.addCleanup(machine.cleanup)
        self.lock = Path(machine.name).resolve() / "video-worker.lock"
        self.pending = self.lock.with_suffix(".pending")
        override = patch.object(batch_lock, "VIDEO_LOCK", self.lock)
        override.start()
        self.addCleanup(override.stop)

    def start_service(self, service):
        tree = TemporaryDirectory()
        self.addCleanup(tree.cleanup)
        base = Path(tree.name).resolve()
        (base / "tmp").mkdir()
        package = Path(__file__).resolve().parents[1] / "backend" / "manai"
        shutil.copytree(package, base / "manai", ignore=shutil.ignore_patterns("__pycache__"))
        context = multiprocessing.get_context("spawn")
        parent, child = context.Pipe()
        self.addCleanup(parent.close)
        process = context.Process(target=run_service, args=(base, child, service, self.lock))
        process.start()
        child.close()
        self.addCleanup(self.stop_service, process)
        self.expect(parent, "ready")
        return process, parent

    def stop_service(self, process):
        if process.is_alive():
            process.kill()
        process.join(5)

    def expect(self, channel, message):
        self.assertTrue(channel.poll(10), f"Timed out waiting for {message}")
        self.assertEqual(channel.recv(), message)

    def check_handoff(self, *, holder=video_service, contender=video_service, kill_owner=False):
        owner, first = self.start_service(holder)
        self.expect(first, "entered")
        waiter, second = self.start_service(contender)
        self.assertFalse(second.poll(.5), "Two video workers entered together")
        if kill_owner:
            owner.kill()
            owner.join(5)
            self.assertIsNotNone(owner.exitcode)
            self.assertNotEqual(owner.exitcode, 0)
        else:
            first.send("release")
            owner.join(5)
            self.assertEqual(owner.exitcode, 0)
        self.expect(second, "entered")
        second.send("release")
        waiter.join(5)
        self.assertEqual(waiter.exitcode, 0)

    def test_different_worktrees_and_temp_dirs_wait_for_video_worker(self):
        self.check_handoff()

    def test_waiter_takes_over_after_worker_is_killed(self):
        self.check_handoff(kill_owner=True)

    def test_comfy_waits_before_submitting_a_wan_video(self):
        self.check_handoff(contender=submit_wan)

    def test_comfy_holds_the_lock_while_waiting_for_wan(self):
        self.check_handoff(holder=submit_wan)

    def test_killed_comfy_client_blocks_a_waiting_direct_worker(self):
        client, first = self.start_service(submit_wan)
        self.expect(first, "entered")
        self.expect(first, "polling")
        with self.assertRaisesRegex(ValueError, "占用"):
            batch_lock.clear_verified_video("waiting-client")
        worker, second = self.start_service(video_service)
        self.assertFalse(second.poll(.5))
        client.kill()
        client.join(5)
        self.assertIsNotNone(client.exitcode)
        self.assertNotEqual(client.exitcode, 0)
        self.expect(second, "pending")
        worker.join(5)
        self.assertEqual(worker.exitcode, 0)
        self.assertIn("prompt_id=wan", self.pending.read_text(encoding="utf-8"))

    def comfy(self, client_id):
        api = Mock(spec=Comfy, port=8189, client_id=client_id)
        api.upload.return_value = "board.png"
        api.submit.return_value = "wan-42"
        return api

    def generate_video(self, api):
        folder = self.lock.parent / api.client_id
        folder.mkdir(exist_ok=True)
        attempt = {"stage": "video", "seed": 42}
        return pipeline.generate(api, settings("纸鹤", "anime", 42), folder,
                                 folder / "board.png", attempt, 10, lambda: None)

    def generate_over_http(self, *responses):
        api = Comfy()
        with (patch.object(api, "upload", return_value="board.png"),
              patch("http.client.HTTPConnection") as http):
            http.return_value.getresponse.side_effect = responses
            self.generate_video(api)

    def test_rejected_prompt_releases_video_without_retry(self):
        response = Mock(status=400)
        response.read.return_value = b'{"error":{"type":"prompt_outputs_failed_validation"}}'
        with self.assertRaisesRegex(RuntimeError, "HTTP 400 /prompt .*prompt_outputs_failed_validation") as error:
            self.generate_over_http(response)
        self.assertNotIsInstance(error.exception, (GenerationError, Pending))
        with batch_lock.video_worker(self.lock.parent):
            self.assertFalse(self.pending.exists())

    def test_prompt_server_error_keeps_video_pending(self):
        with self.assertRaisesRegex(Pending, "HTTP 503"):
            self.generate_over_http(Mock(status=503, read=Mock(return_value=b"")))
        self.assertTrue(self.pending.exists())

    def test_lost_submission_response_keeps_video_pending(self):
        with self.assertRaisesRegex(Pending, "提交结果未知"):
            self.generate_over_http(ConnectionResetError())
        self.assertTrue(self.pending.exists())

    def test_unconfirmed_execution_error_keeps_video_pending(self):
        submitted = Mock(status=200, read=Mock(return_value=b'{"prompt_id":"wan"}'))
        history = Mock(status=200, read=Mock(return_value=b'{"wan":{"status":{"status_str":"error"}}}'))
        with self.assertRaisesRegex(RuntimeError, "执行未完成"):
            self.generate_over_http(submitted, history)
        self.assertIn("prompt_id=wan", self.pending.read_text(encoding="utf-8"))

    def test_unknown_submission_blocks_direct_inference(self):
        def interrupted_submit(graph):
            evidence = self.pending.read_text(encoding="utf-8")
            self.assertIn("port=8189", evidence)
            self.assertIn("client_id=client-a", evidence)
            raise Pending("提交结果未知")

        api = self.comfy("client-a")
        api.submit.side_effect = interrupted_submit
        with self.assertRaisesRegex(Pending, "提交结果未知") as error:
            self.generate_video(api)
        self.assertIn(str(self.pending), str(error.exception))
        with self.assertRaisesRegex(Pending, "待核验"), batch_lock.video_worker(self.lock.parent):
            self.fail("A direct worker entered while the ComfyUI job was unresolved")

    def test_poll_timeout_keeps_prompt_evidence_and_blocks_resubmission(self):
        api = self.comfy("client-a")
        api.wait.side_effect = Pending("等待超时")
        with self.assertRaisesRegex(Pending, "等待超时"):
            self.generate_video(api)
        other = self.comfy("client-b")
        with self.assertRaisesRegex(Pending, "待核验"):
            self.generate_video(other)
        other.submit.assert_not_called()
        evidence = self.pending.read_text(encoding="utf-8")
        self.assertIn("client_id=client-a", evidence)
        self.assertIn("prompt_id=wan-42", evidence)

    def test_manual_recovery_only_clears_the_verified_client(self):
        api = self.comfy("client-a")
        api.submit.side_effect = Pending("提交结果未知")
        with self.assertRaises(Pending):
            self.generate_video(api)
        with self.assertRaises(Pending):
            batch_lock.clear_verified_video("client-b")
        with self.assertRaises(Pending), batch_lock.video_worker(self.lock.parent):
            self.fail("A different client's marker was removed")
        batch_lock.clear_verified_video("client-a")
        with batch_lock.video_worker(self.lock.parent):
            self.assertFalse(self.pending.exists())

    def test_confirmed_service_failure_releases_video_for_retry(self):
        api = self.comfy("client-a")
        api.wait.side_effect = GenerationError("采样失败")
        with self.assertRaisesRegex(GenerationError, "采样失败"):
            self.generate_video(api)
        with batch_lock.video_worker(self.lock.parent):
            self.assertFalse(self.pending.exists())

    def test_completed_job_releases_even_if_output_frames_are_missing(self):
        api = self.comfy("client-a")
        api.wait.return_value = {"status": {"completed": True}, "outputs": {}}
        with self.assertRaisesRegex(GenerationError, "实际 0 帧"):
            self.generate_video(api)
        with batch_lock.video_worker(self.lock.parent):
            self.assertFalse(self.pending.exists())

    def test_unknown_image_submission_does_not_reserve_video(self):
        api = self.comfy("image-client")
        api.submit.side_effect = Pending("图片提交结果未知")
        attempt = {"stage": "character", "seed": 42}
        with self.assertRaisesRegex(Pending, "图片提交结果未知"):
            pipeline.generate(api, settings("纸鹤", "anime", 42), self.lock.parent,
                              None, attempt, 10, lambda: None)
        with batch_lock.video_worker(self.lock.parent):
            self.assertFalse(self.pending.exists())

    def test_acceptance_locks_only_conflict_in_the_same_directory(self):
        with TemporaryDirectory() as first, TemporaryDirectory() as second:
            lock = Path(first) / "p22-worker.lock"
            with batch_lock.exclusive(lock), batch_lock.exclusive(Path(second) / lock.name):
                with self.assertRaisesRegex(ValueError, "验收服务已被占用"), batch_lock.exclusive(lock):
                    pass
