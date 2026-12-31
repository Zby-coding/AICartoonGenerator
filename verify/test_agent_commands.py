import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.agent_loop import commands


class AgentCommandsTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="中文 work ")
        self.addCleanup(temp.cleanup)
        self.cwd = Path(temp.name).resolve()
        self.log = self.cwd / "调用 logs" / "check.1"

    def read(self, suffix):
        return Path(f"{self.log}.{suffix}").read_text(encoding="utf-8")

    def test_failing_check_preserves_arguments_input_and_commit(self):
        script = """
import os, sys
print(os.getcwd(), sys.argv[1], os.environ['CHECK_NAME'])
print(sys.stdin.read(), end='')
print('诊断', file=sys.stderr)
sys.exit(7)
"""
        argv = [sys.executable, "-B", "-c", script, "a & b 中文"]
        prompt = "校验 line one\n第二行"
        sha = "74c811a13ff93f95670ad55932def1a602c079ca"
        result = commands.execute(
            argv, self.cwd, input_text=prompt, log=self.log, timeout=10, sha=sha,
            env={**os.environ, "CHECK_NAME": "检查"},
        )
        self.assertEqual(result.code, 7)
        self.assertFalse(result.timed_out)
        self.assertGreater(result.seconds, 0)
        self.assertEqual(result.stdout, f"{self.cwd} a & b 中文 检查\n{prompt}")
        self.assertEqual(result.stderr, "诊断\n")
        self.assertEqual(self.read("stdout.log"), result.stdout)
        self.assertEqual(self.read("stderr.log"), result.stderr)
        self.assertEqual(self.read("prompt.txt"), prompt)
        self.assertEqual(result.usage, {
            "input_tokens": None, "output_tokens": None,
            "cached_input_tokens": None, "cost_usd": None,
        })
        record = json.loads(self.read("json"))
        self.assertEqual(record["argv"], argv)
        self.assertEqual(record["sha"], sha)
        self.assertEqual(record["code"], 7)
        self.assertEqual(record["seconds"], result.seconds)
        self.assertEqual(record["usage"], result.usage)
        self.assertFalse(record["timed_out"])

    def test_recovery_sees_running_command_and_live_logs_then_completion(self):
        script = """
import json, sys, time
from pathlib import Path
from scripts.agent_loop.commands import active
log = Path(sys.argv[1])
print('正文', flush=True)
print('诊断', file=sys.stderr, flush=True)
for attempt in range(200):
    path = Path(f'{log}.json')
    if path.exists() and (record := json.loads(path.read_text('utf-8'))).get('pid'):
        break
    time.sleep(0.01)
print(json.dumps([record, active(log), Path(f'{log}.stdout.log').read_text('utf-8'),
                  Path(f'{log}.stderr.log').read_text('utf-8')]))
"""
        self.assertFalse(commands.active(self.log))
        result = commands.execute(
            [sys.executable, "-B", "-c", script, self.log], self.cwd, log=self.log, timeout=10,
            env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])},
        )
        self.assertEqual(result.code, 0, result.stderr)
        started, running, body, diagnostic = json.loads(result.stdout.splitlines()[1])
        self.assertTrue(running)
        self.assertIsNone(started.get("code"))
        self.assertEqual((body, diagnostic), ("正文\n", "诊断\n"))
        finished = json.loads(self.read("json"))
        self.assertEqual(finished["pid"], started["pid"])
        self.assertGreaterEqual(finished["finished_at"], started["started_at"])
        self.assertFalse(commands.active(self.log))
        self.assertFalse(Path(f"{self.log}.prompt.txt").exists())

    def test_timeout_stops_parent_and_child_before_returning(self):
        script = """
import subprocess, sys
child = "import os, time; print(os.getpid(), flush=True); time.sleep(3)"
subprocess.run([sys.executable, '-B', '-c', child])
"""
        result = commands.execute(
            [sys.executable, "-B", "-c", script], self.cwd, log=self.log, timeout=1,
        )
        self.assertTrue(result.timed_out)
        self.assertNotEqual(result.code, 0)
        self.assertTrue(result.stdout.strip().isdigit())
        record = json.loads(self.read("json"))
        self.assertTrue(record["timed_out"])
        self.assertEqual(result.code, record["code"])
        self.assertFalse(commands.active(self.log))
        if os.name == "posix":
            for pid in (record["pid"], int(result.stdout)):
                with self.assertRaises(ProcessLookupError):
                    os.kill(pid, 0)

    @unittest.skipUnless(os.name == "posix", "POSIX process group without its leader")
    def test_unfinished_descendant_prevents_success_after_parent_exits(self):
        script = """
import subprocess, sys
subprocess.Popen([sys.executable, '-B', '-c', 'import time; time.sleep(1)'],
                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
"""
        with self.assertRaises(commands.UnsafeProcessError):
            commands.execute([sys.executable, "-B", "-c", script], self.cwd,
                             log=self.log, timeout=10)
        record = json.loads(self.read("json"))
        self.assertTrue(record["unsafe"])
        self.assertNotIn("finished_at", record)
        self.assertTrue(commands.active(self.log))

    def test_recovery_pauses_when_execution_cannot_be_verified(self):
        self.log.parent.mkdir()
        for evidence in ("{", "[]", "{}", '{"pid": null}', '{"pid": -1}', '{"pid": true}'):
            with self.subTest(evidence=evidence):
                Path(f"{self.log}.json").write_text(evidence, encoding="utf-8")
                with self.assertRaises(commands.UnsafeProcessError):
                    commands.active(self.log)

    def test_recovery_requires_local_process_evidence(self):
        self.log.parent.mkdir()
        record = {"pid": os.getpid()}
        if os.name == "posix":
            record["job"] = "windows-job"
        Path(f"{self.log}.json").write_text(json.dumps(record), encoding="utf-8")
        with self.assertRaises(commands.UnsafeProcessError):
            commands.active(self.log)

    def emit(self, body, diagnostic=""):
        script = "import sys; sys.stdout.write(sys.argv[1]); sys.stderr.write(sys.argv[2])"
        return commands.execute(
            [sys.executable, "-B", "-c", script, body, diagnostic],
            self.cwd, log=self.log, timeout=10,
        )

    def test_codex_counts_completed_turns_from_stdout_only(self):
        body = (
            'progress\n{"type":"item.completed","usage":{"output_tokens":900}}\n'
            '{"type":"turn.completed","usage":{"input_tokens":15,"cached_input_tokens":4,'
            '"output_tokens":3}}\n'
            '{"type":"turn.completed","usage":{"input_tokens":10,"cached_input_tokens":0,'
            '"output_tokens":2}}\n'
        )
        result = self.emit(body, '{"type":"turn.completed","usage":{"output_tokens":99}}')
        self.assertEqual(result.stdout, body)
        self.assertEqual(result.usage, {
            "input_tokens": 25, "output_tokens": 5,
            "cached_input_tokens": 4, "cost_usd": None,
        })
        self.assertEqual(json.loads(self.read("json"))["usage"], result.usage)

    def test_claude_returns_review_text_and_reported_cost(self):
        review = "中文审查\n结论"
        body = json.dumps({
            "type": "result", "subtype": "success", "is_error": False, "result": review,
            "usage": {"input_tokens": 8, "cache_read_input_tokens": 6, "output_tokens": 0},
            "total_cost_usd": 0.023,
        }, indent=2, ensure_ascii=False)
        result = self.emit(body, "diagnostic")
        self.assertEqual(commands.claude_text(result), review)
        self.assertEqual(self.read("stdout.log"), body)
        self.assertEqual(result.usage, {
            "input_tokens": 8, "output_tokens": 0,
            "cached_input_tokens": 6, "cost_usd": 0.023,
        })
        self.assertEqual(json.loads(self.read("json"))["usage"], result.usage)

    def test_failed_claude_call_preserves_usage_but_cannot_supply_review_text(self):
        result = self.emit('{"is_error":true,"result":"failed","usage":{"output_tokens":2}}')
        self.assertEqual(result.usage["output_tokens"], 2)
        self.assertIsNone(result.usage["cost_usd"])
        with self.assertRaises(ValueError):
            commands.claude_text(result)

    def test_plain_review_text_excludes_diagnostics(self):
        result = self.emit("评审正文\n", '{"is_error":true,"usage":{"input_tokens":123}}')
        self.assertEqual(commands.claude_text(result), "评审正文\n")
        self.assertIsNone(result.usage["input_tokens"])

    def test_missing_executable_records_failure_and_allows_recovery(self):
        result = commands.execute([self.cwd / "未安装工具"], self.cwd, log=self.log, timeout=5)
        self.assertNotEqual(result.code, 0)
        self.assertFalse(result.timed_out)
        self.assertTrue(result.stderr)
        self.assertEqual(result.stderr, self.read("stderr.log"))
        self.assertEqual(json.loads(self.read("json"))["code"], result.code)
        self.assertFalse(commands.active(self.log))

    @unittest.skipUnless(os.name == "posix", "POSIX process group permissions")
    def test_unverifiable_tree_pauses_and_retains_usage_without_completion(self):
        with patch("os.killpg", side_effect=PermissionError("denied")):
            with self.assertRaises(commands.UnsafeProcessError):
                self.emit('{"type":"turn.completed","usage":{"input_tokens":12}}')
            with self.assertRaises(commands.UnsafeProcessError):
                commands.active(self.log)
        record = json.loads(self.read("json"))
        self.assertIn("denied", record["unsafe"])
        self.assertNotIn("finished_at", record)
        self.assertNotIn("code", record)
        self.assertEqual(record["usage"]["input_tokens"], 12)

    def test_retry_preserves_unresolved_invocation_evidence(self):
        self.log.parent.mkdir()
        started = '{"started_at": 1, "argv": ["check"]}'
        Path(f"{self.log}.json").write_text(started, encoding="utf-8")
        with self.assertRaises(commands.UnsafeProcessError):
            self.emit("retry")
        self.assertEqual(self.read("json"), started)

    def test_recovery_checks_the_recorded_pid_even_if_the_group_is_absent(self):
        self.emit("finished")
        record = json.loads(self.read("json"))
        del record["finished_at"]
        argv = [sys.executable, "-B", "-c", "import sys; sys.stdin.read()"]
        with subprocess.Popen(argv, stdin=subprocess.PIPE) as process:
            record["pid"] = process.pid
            Path(f"{self.log}.json").write_text(json.dumps(record), encoding="utf-8")
            self.assertTrue(commands.active(self.log))
        self.assertFalse(commands.active(self.log))
