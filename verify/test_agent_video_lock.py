import multiprocessing
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest


def run_service(base, channel, service):
    os.chdir(base)
    sys.path.insert(0, str(base))
    temp = str(base / "tmp")
    os.environ.update(TMPDIR=temp, TEMP=temp, TMP=temp)
    service(base, channel)


def video_service(base, channel):
    from manai.batch_lock import video_worker

    channel.send("ready")
    with video_worker(base):
        channel.send("entered")
        channel.recv()


def submit_wan(base, channel):
    from manai.comfy import Cancelled
    from manai.graphs import settings
    from manai.pipeline import generate

    class LocalComfy:
        def upload(self, source):
            return source.name

        def submit(self, graph):
            channel.send("entered")
            return "wan"

        def wait(self, prompt_id, timeout):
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
        process = context.Process(target=run_service, args=(base, child, service))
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

    def test_acceptance_locks_only_conflict_in_the_same_directory(self):
        from backend.manai.batch_lock import exclusive

        with TemporaryDirectory() as first, TemporaryDirectory() as second:
            lock = Path(first) / "p22-worker.lock"
            with exclusive(lock), exclusive(Path(second) / lock.name):
                with self.assertRaisesRegex(ValueError, "验收服务已被占用"), exclusive(lock):
                    pass
