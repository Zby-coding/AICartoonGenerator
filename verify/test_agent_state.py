from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts.agent_loop.state import Store


FIRST = ".scratch/agents/issues/01-first.md"
SECOND = ".scratch/agents/issues/02-second.md"
INFO = {"root": "/repo", "target": "master", "base": "abc1234", "config": {}, "publish": False}


class StateTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name) / "运行 #1"

    def test_readonly_check_finds_history_without_creating_state(self):
        check = Store(self.directory, readonly=True)
        self.assertIsNone(check.prior(FIRST))
        self.assertEqual(check.latest(), "")
        self.assertFalse(self.directory.exists())

        store = Store(self.directory)
        tasks = {FIRST: {"phase": "ready", "base": "abc1234"}}
        self.assertIsNone(store.create("old", INFO, tasks))
        store.create("new", INFO, {SECOND: {"phase": "waiting"}})
        self.assertEqual(check.latest(), "new")
        batch = check.read("old")
        self.assertEqual(batch["id"], "old")
        self.assertEqual(batch["control"], "run")
        self.assertEqual(batch["info"], INFO)
        self.assertEqual(batch["tasks"][FIRST]["phase"], "ready")
        self.assertEqual(check.prior(FIRST)["batch_id"], "old")
        self.assertIsNone(check.prior("unknown.md"))
        with self.assertRaises(PermissionError):
            check.create("extra", INFO, tasks)

    def test_checkpoints_merge_concurrent_changes_and_survive_control_commands(self):
        store = Store(self.directory)
        store.create("run", INFO, {FIRST: {"phase": "testing", "attempts": 2}})
        store.save("run", FIRST, intent={"action": "test", "commit": "abc1234"})
        store.control("run", "pause")
        with ThreadPoolExecutor(max_workers=6) as pool:
            writes = [
                pool.submit(store.save, "run", FIRST, **{f"check_{index}": index})
                for index in range(12)
            ]
            for write in writes:
                write.result()
        store.control("run", "stop")
        resumed = Store(self.directory)
        self.assertEqual(resumed.read("run")["control"], "stop")
        resumed.control("run", "run")
        resumed.save("run", FIRST, phase="review", intent=None, result={"exit": 0})
        with self.assertRaises(ValueError):
            resumed.control("run", "unexpected")
        batch = store.read("run")
        self.assertEqual(batch["control"], "run")
        task = batch["tasks"][FIRST]
        self.assertEqual(task["phase"], "review")
        self.assertIsNone(task["intent"])
        self.assertEqual(task["attempts"], 2)
        self.assertEqual(task["result"], {"exit": 0})
        self.assertEqual([task[f"check_{index}"] for index in range(12)], list(range(12)))

    def test_only_one_concurrent_claim_wins_across_batches_and_store_instances(self):
        store = Store(self.directory)
        other = Store(self.directory)
        for batch in ("one", "two"):
            store.create(batch, INFO, {FIRST: {"phase": "ready"}})
        contenders = [(store, "one"), (other, "two")] * 5
        with ThreadPoolExecutor(max_workers=10) as pool:
            claims = [
                pool.submit(client.claim, batch, FIRST, "implementation", ["file:x"], 10)
                for client, batch in contenders
            ]
            winners = [pair for pair, claim in zip(contenders, claims) if claim.result()]
        self.assertEqual(len(winners), 1)
        winner, batch = winners[0]
        check = Store(self.directory, readonly=True)
        holder = check.prior(FIRST)
        self.assertEqual(holder["batch_id"], batch)
        self.assertEqual(holder["pid"], os.getpid())
        self.assertTrue(holder["owner"])
        self.assertEqual(holder["stage"], "implementation")
        self.assertEqual(holder["resources"], ["file:x"])
        loser = other if winner is store else store
        with self.assertRaises(RuntimeError):
            loser.release(batch, FIRST)
        with self.assertRaises(RuntimeError):
            loser.save(batch, FIRST, phase="done")
        self.assertEqual(check.read(batch)["tasks"][FIRST]["phase"], "ready")
        winner.save(batch, FIRST, phase="testing", head_commit="abc1234")
        winner.release(batch, FIRST)
        prior = check.prior(FIRST)
        self.assertFalse(prior["owner"])
        self.assertEqual(prior["head_commit"], "abc1234")

    def test_global_stage_slots_and_resources_are_released_at_checkpoints(self):
        store = Store(self.directory)
        paths = [f"{index}.md" for index in range(8)]
        store.create("one", INFO, {path: {"phase": "ready"} for path in paths})
        store.create("two", INFO, {FIRST: {"phase": "ready"}, SECOND: {"phase": "ready"}})
        with ThreadPoolExecutor(max_workers=8) as pool:
            claims = [
                pool.submit(store.claim, "one", path, "implementation", [path], 2)
                for path in paths
            ]
            active = [path for path, claim in zip(paths, claims) if claim.result()]
        self.assertEqual(len(active), 2)
        self.assertFalse(store.claim("two", FIRST, "implementation", [], 2))
        self.assertFalse(store.claim("two", FIRST, "review", ["gpu", active[0]], 2))
        self.assertTrue(store.claim("two", SECOND, "review", ["gpu"], 2))
        store.release("one", active[0])
        for action in ("pause", "stop"):
            store.control("two", action)
            self.assertFalse(store.claim("two", FIRST, "implementation", [active[0]], 2))
        store.release("two", SECOND)
        store.control("two", "run")
        self.assertTrue(store.claim("two", FIRST, "implementation", [active[0]], 2))

    def test_a_new_batch_cannot_restart_an_unfinished_card_between_stages(self):
        store = Store(self.directory)
        store.create("old", INFO, {FIRST: {"phase": "ready"}})
        self.assertTrue(store.claim("old", FIRST, "implementation", [], 1))
        store.save("old", FIRST, phase="testing", head_commit="abc1234")
        store.release("old", FIRST)
        store.create("new", INFO, {FIRST: {"phase": "ready"}, SECOND: {"phase": "ready"}})
        self.assertEqual(Store(self.directory, readonly=True).prior(FIRST)["batch_id"], "old")
        self.assertFalse(store.claim("new", FIRST, "implementation", [], 2))
        store.save("new", FIRST, error="duplicate")
        self.assertEqual(store.prior(FIRST)["batch_id"], "old")
        self.assertTrue(store.claim("new", SECOND, "implementation", [], 2))
        self.assertTrue(store.claim("old", FIRST, "test", [], 1))

    def test_recovery_requires_a_verifiably_dead_local_owner_and_preserves_intent(self):
        store = Store(self.directory)
        store.create("run", INFO, {FIRST: {"phase": "testing"}, SECOND: {"phase": "ready"}})
        self.assertTrue(store.claim("run", FIRST, "test", ["gpu"], 1))
        with self.assertRaises(RuntimeError):
            Store(self.directory).recover("run", FIRST)
        store.release("run", FIRST)

        worker = """
import sys
from pathlib import Path
from scripts.agent_loop.state import Store

store = Store(Path(sys.argv[1]))
if not store.claim("run", sys.argv[2], "test", ["gpu"], 1):
    raise RuntimeError("worker could not claim task")
store.save("run", sys.argv[2], intent="verify", head_commit="abc1234")
"""
        subprocess.run([sys.executable, "-B", "-c", worker, self.directory, FIRST], check=True)
        self.assertFalse(store.claim("run", FIRST, "review", [], 1))
        self.assertFalse(store.claim("run", SECOND, "test", ["gpu"], 1))
        with patch("socket.gethostname", return_value="other-node"), self.assertRaises(RuntimeError):
            store.recover("run", FIRST)
        self.assertTrue(store.prior(FIRST)["owner"])
        store.recover("run", FIRST)
        store.recover("run", FIRST)
        task = store.prior(FIRST)
        self.assertFalse(task["owner"])
        self.assertEqual(task["intent"], "verify")
        self.assertEqual(task["head_commit"], "abc1234")
        self.assertIsNone(task["stage_seconds"]["test"])
        self.assertTrue(store.claim("run", SECOND, "test", ["gpu"], 1))

    def test_mainline_release_waits_for_ci_across_batches_and_restarts(self):
        store = Store(self.directory)
        store.create("old", INFO, {FIRST: {"phase": "approved"}})
        store.create("new", INFO, {SECOND: {"phase": "approved"}})
        store.create("other", dict(INFO, target="next"), {"other.md": {"phase": "approved"}})
        self.assertTrue(store.claim("old", FIRST, "release", [], 2))
        self.assertFalse(store.claim("new", SECOND, "release", [], 2))
        self.assertTrue(store.claim("other", "other.md", "release", [], 1))
        store.release("other", "other.md")
        store.save("old", FIRST, phase="ci", merge_commit="abc1234", release_pending=True)
        store.release("old", FIRST)

        resumed = Store(self.directory)
        self.assertFalse(resumed.claim("new", SECOND, "release", [], 1))
        self.assertTrue(resumed.claim("old", FIRST, "release", [], 1))
        resumed.save("old", FIRST, phase="reopened", error="CI failed")
        resumed.release("old", FIRST)
        self.assertTrue(resumed.prior(FIRST)["release_pending"])
        self.assertFalse(resumed.claim("new", SECOND, "release", [], 1))
        for stage in ("implementation", "test", "review"):
            self.assertTrue(resumed.claim("new", SECOND, stage, [], 1))
            resumed.release("new", SECOND)
        self.assertTrue(resumed.claim("old", FIRST, "release", [], 1))
        resumed.save("old", FIRST, phase="done", release_pending=False)
        resumed.release("old", FIRST)
        self.assertTrue(resumed.claim("new", SECOND, "release", [], 1))

    def test_budget_counts_each_call_once_and_uses_known_partial_measurements(self):
        store = Store(self.directory)
        store.create("run", INFO, {FIRST: {"phase": "ready"}, SECOND: {"phase": "ready"}})
        usage = {"input_tokens": 8, "output_tokens": 2, "cached_input_tokens": 6, "cost_usd": 0.1}
        with ThreadPoolExecutor(max_workers=4) as pool:
            records = [
                pool.submit(store.record, "run", FIRST, "call-1", "codex", usage, 1.5)
                for _ in range(4)
            ]
            for record in records:
                record.result()
        resumed = Store(self.directory)
        resumed.record("run", FIRST, "call-1", "codex", usage, 1.5)
        self.assertFalse(resumed.budget_reached("run", FIRST, {"task_tokens": 11, "task_usd": 0.2}))
        self.assertTrue(resumed.budget_reached("run", FIRST, {"task_tokens": 10}))
        self.assertTrue(resumed.budget_reached("run", FIRST, {"task_usd": 0.1}))
        self.assertFalse(resumed.budget_reached("run", SECOND, {"task_tokens": 10}))
        resumed.control("run", "pause")
        partial = {"input_tokens": None, "output_tokens": 4, "cost_usd": None}
        resumed.record("run", SECOND, "retry", "claude", partial, 1)
        resumed.record("run", SECOND, "retry-2", "claude", {}, 2)
        resumed.record("run", SECOND, "final", "claude", {"cost_usd": 0.7}, 1)
        self.assertFalse(resumed.budget_reached("run", SECOND, {"task_usd": 0.8, "batch_tokens": 15}))
        self.assertTrue(resumed.budget_reached("run", SECOND, {"batch_tokens": 14}))
        self.assertTrue(resumed.budget_reached("run", FIRST, {"batch_usd": 0.8}))
        self.assertFalse(resumed.budget_reached("run", SECOND, {}))

    def test_report_exports_single_task_handoff_and_usage_from_saved_state(self):
        store = Store(self.directory)
        task = {
            "phase": "approved", "branch": "codex/agent/01-first", "worktree": "work",
            "logs": "review.log", "rounds": 1, "verdict": "APPROVED",
            "reviewed_commit": "abc1234", "head_commit": "def5678", "error": None,
        }
        store.create("single", INFO, {FIRST: task})
        usage = {"input_tokens": 10, "output_tokens": 2, "cached_input_tokens": 0, "cost_usd": 0.02}
        store.record("single", FIRST, "impl", "codex", usage, 1.5)
        store.record("single", FIRST, "review", "claude", usage, 0.5)
        report = Store(self.directory).report("single")
        output = self.directory / "single"
        self.assertEqual(json.loads((output / "result.json").read_text("utf-8")), report)
        self.assertEqual(report["status"], "approved")
        self.assertEqual(report["ticket"], FIRST)
        self.assertEqual(report["base_ref"], "master")
        self.assertEqual(report["base_commit"], "abc1234")
        fields = ("branch", "worktree", "logs", "rounds", "verdict", "reviewed_commit", "head_commit", "error")
        for field in fields:
            self.assertEqual(report[field], task[field])
        self.assertEqual(report["tasks"][FIRST]["usage"], report["usage"])
        self.assertEqual(report["usage"]["calls"], 2)
        self.assertEqual(report["usage"]["seconds"], 2)
        self.assertEqual(report["usage"]["roles"]["codex"]["calls"], 1)
        self.assertEqual(report["usage"]["roles"]["claude"]["seconds"], 0.5)
        self.assertEqual(report["usage"]["input_tokens"], 20)
        self.assertEqual(report["usage"]["cost_usd"], 0.04)
        self.assertEqual(report["usage"]["cached_input_tokens"], 0)
        markdown = (output / "report.md").read_text("utf-8")
        for evidence in (FIRST, "approved", "abc1234", "def5678", "review.log", "codex", "claude"):
            self.assertIn(evidence, markdown)

    def test_legacy_status_tracks_running_and_failed_single_task(self):
        store = Store(self.directory)
        store.create("single", INFO, {FIRST: {"phase": "testing"}})
        self.assertEqual(store.report("single")["status"], "running")
        store.save("single", FIRST, phase="failed", error="check failed")
        result = store.report("single")
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["error"], "check failed")
        self.assertIsNone(result["review"]["first_pass_rate"])

    def test_report_distinguishes_unknown_usage_from_zero_and_counts_valid_reviews(self):
        store = Store(self.directory)
        store.create("batch", INFO, {
            FIRST: {"phase": "done", "rounds": 1, "verdict": "APPROVED"},
            SECOND: {"phase": "approved", "rounds": 2, "verdict": "APPROVED"},
            "third.md": {"phase": "failed", "error": "connection lost"},
            "fourth.md": {"phase": "ready", "attempts": 3},
        })
        store.record("batch", FIRST, "call", "claude", {"input_tokens": 0, "cost_usd": 0}, 1)
        store.record("batch", SECOND, "call", "claude", {"input_tokens": None}, 2)
        store.record("batch", "third.md", "retry", "codex", {}, 3)
        self.assertTrue(store.claim("batch", "fourth.md", "implementation", ["file:x"], 1))
        check = Store(self.directory, readonly=True)
        report = check.report("batch")
        self.assertFalse((self.directory / "batch").exists())
        self.assertEqual(report["progress"], {
            "total": 4, "completed": 1, "running": 1, "waiting": 1, "failed": 1,
        })
        self.assertEqual(report["review"]["first_pass_rate"], 0.5)
        self.assertEqual(report["review"]["average_reworks"], 0.5)
        self.assertEqual(report["usage"]["calls"], 3)
        self.assertEqual(report["usage"]["seconds"], 6)
        self.assertIsNone(report["usage"]["input_tokens"])
        self.assertIsNone(report["usage"]["cost_usd"])
        self.assertEqual(report["tasks"][FIRST]["usage"]["cost_usd"], 0)
        self.assertIsNone(report["tasks"][SECOND]["usage"]["cost_usd"])
        store.report("batch")
        markdown = (self.directory / "batch" / "report.md").read_text("utf-8")
        for evidence in ("未知", "首轮通过率 50%", "平均返工 0.5", "file:x", "connection lost"):
            self.assertIn(evidence, markdown)

    def test_stage_time_includes_active_and_retried_work_but_excludes_waits(self):
        store = Store(self.directory)
        store.create("batch", INFO, {FIRST: {"phase": "testing"}, SECOND: {"phase": "testing"}})
        with patch("time.time", return_value=100):
            self.assertTrue(store.claim("batch", FIRST, "test", [], 2))
        with patch("time.time", return_value=103):
            store.release("batch", FIRST)
        with patch("time.time", return_value=200):
            self.assertTrue(store.claim("batch", FIRST, "test", [], 2))
            self.assertTrue(store.claim("batch", SECOND, "review", [], 1))
        with patch("time.time", return_value=205):
            active = store.read("batch")["tasks"][FIRST]
            self.assertEqual(active["stage_seconds"]["test"], 8)
            store.release("batch", FIRST)
            store.release("batch", SECOND)
        report = Store(self.directory).report("batch")
        self.assertEqual(report["stage_seconds"], {"test": 8, "review": 5})
        self.assertEqual(report["tasks"][FIRST]["stage_seconds"], {"test": 8})
