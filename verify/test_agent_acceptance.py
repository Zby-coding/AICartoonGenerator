import json
from pathlib import Path
import subprocess
import sys
import time
from unittest.mock import patch

from scripts.agent_loop.commands import active
from scripts.agent_loop.state import Store
from scripts.agent_loop.tickets import load_tickets
from scripts.agent_loop.workflow import drive
from verify.test_agent_workflow import FIRST, ISSUES, SECOND, WorkflowFixture


VERSION = "asset/docs/04-规格与任务/P9.5任务卡/02-restore-backup.md"


class AcceptanceTests(WorkflowFixture):
    def test_six_ticket_batch_runs_in_parallel_and_delivers_each_merge_once(self):
        paths = [f"{ISSUES}/{number:02}-build.md" for number in range(1, 7)]
        for path, dependency in zip(paths, ["None", "01", "01", "01", "02 AND 03", "04 AND 05"]):
            self.ticket(path, f"Blocked by: {dependency}")
        base = self.commit()
        self.remote()
        self.env.update(TASK_02="parallel", TASK_03="parallel")
        self.assertEqual(self.invoke("check", ISSUES, "--publish")["ready"], [FIRST])
        result = self.invoke("run", ISSUES, "--publish")
        self.assertEqual(result["progress"]["completed"], 6, result["progress"])
        self.assertEqual(self.invoke("resume", result["id"]), result)
        tasks = [result["tasks"][path] for path in paths]
        self.assertFalse((self.directory / "serialized").exists())
        executions = []
        for task in tasks:
            log, = Path(task["logs"]).glob("codex-*.json")
            executions.append(json.loads(log.read_text("utf-8")))
            self.assertEqual(task["ci"]["checks"]["check"]["head_sha"], task["merge_commit"])
        second, third, fourth = executions[1:4]
        first_free = min(second["finished_at"], third["finished_at"])
        self.assertLess(max(second["started_at"], third["started_at"]), first_free)
        self.assertGreaterEqual(fourth["started_at"], first_free)
        pushes = [line for line in self.actions.read_text().splitlines() if line.endswith(" push")]
        self.assertCountEqual(pushes, [f"{number:02} push" for number in range(1, 7)])
        main = self.git("rev-list", "--first-parent", "--reverse", f"{base}..origin/master").splitlines()
        self.assertCountEqual(main, [task["merge_commit"] for task in tasks])
        for task in tasks:
            parents = self.git("show", "-s", "--format=%P", task["merge_commit"])
            self.assertEqual(parents, f"{task['base']} {task['head_commit']}")
        self.assertEqual(main[0], tasks[0]["merge_commit"])
        self.assertEqual(main[-1], tasks[-1]["merge_commit"])

    def test_linked_checkout_uses_the_pinned_grant_and_rechecks_a_moved_mainline(self):
        self.ticket(FIRST, checks=[["git", "rev-parse", "HEAD"]])
        self.ticket(SECOND, "Blocked by: 01\nPublish: false")
        base = self.commit()
        self.remote("pending")
        approved = self.invoke("run", ISSUES)
        first = approved["tasks"][FIRST]
        self.assertEqual(first["phase"], "approved")
        self.assertEqual(approved["progress"]["completed"], 0)
        self.assertFalse(self.calls("02"))
        linked = self.directory / "另一棵树"
        self.git("worktree", "add", "-q", "-b", "other", str(linked), base)
        (linked / SECOND).write_text("Status: ready-for-agent\nPublish: true\n", encoding="utf-8")
        (self.root / "other.txt").write_text("advance")
        moved = self.commit()
        self.git("push", "origin", "master")
        pending = self.invoke("run", ISSUES, "--publish", cwd=linked)
        updated = pending["tasks"][FIRST]
        self.assertEqual(pending["id"], approved["id"])
        self.assertEqual(updated["phase"], "ci", updated.get("error"))
        self.assertEqual(updated["rounds"], 2)
        parents = self.git("show", "-s", "--format=%P", updated["reviewed_commit"])
        self.assertEqual(parents, f"{first['head_commit']} {moved}")
        for check, review in zip(updated["checks"], [first, updated], strict=True):
            stdout = Path(check["log"] + ".stdout.log").read_text().strip()
            self.assertEqual(stdout, review["reviewed_commit"])
        self.assertFalse(self.calls("02"))
        self.ci.write_text("success")
        done = self.invoke("resume", pending["id"], cwd=linked)
        self.assertEqual(done["progress"]["completed"], 1)
        self.assertEqual(done["tasks"][SECOND]["phase"], "approved")
        self.assertFalse(done["tasks"][SECOND]["publish"])
        self.assertEqual(done["tasks"][SECOND]["base"], updated["merge_commit"])
        self.assertEqual(self.actions.read_text().splitlines(), ["01 integrate", "01 merge", "01 push"])
        self.assertEqual(self.git("-C", str(linked), "rev-parse", "HEAD"), base)

    def test_legacy_chinese_approval_needs_remote_ci_and_an_unverified_done_stays_manual(self):
        folder = VERSION.rsplit("/", 1)[0]
        old = f"{folder}/01-create-backup.md"
        unknown = f"{folder}/03-list.md"
        self.ticket(old)
        self.ticket(VERSION, "Module: project\nAction: restore-backup\n**Blocked by:** 01")
        (self.root / unknown).write_text("Status: done\n\n## Comments\nVerdict: APPROVED\n", encoding="utf-8")
        reviewed = self.commit()
        with (self.root / old).open("a", encoding="utf-8") as ticket:
            ticket.write(f"\n## Claude Review\n审核 SHA：{reviewed}\n"
                         "## Standards\n通过\n## Spec\n通过\nVerdict: APPROVED\n")
        handoff = self.commit()
        self.remote("pending")
        pending = self.invoke("run", folder)
        self.assertEqual(pending["tasks"][old]["phase"], "ci")
        self.assertEqual(pending["tasks"][unknown]["phase"], "manual")
        self.assertEqual(pending["tasks"][VERSION]["phase"], "waiting")
        self.assertEqual(pending["usage"]["calls"], 0)
        self.ci.write_text("success")
        tasks = self.invoke("resume", pending["id"])["tasks"]
        self.assertEqual(tasks[old]["phase"], "done")
        self.assertEqual(tasks[old]["reviewed_commit"], reviewed)
        self.assertEqual(tasks[old]["merge_commit"], handoff)
        self.assertEqual(tasks[VERSION]["phase"], "approved")
        self.assertEqual(self.invoke("run", old)["usage"]["calls"], 0)
        self.assertFalse(self.calls("01") or self.calls("03"))

    def interrupt(self, stage, *command):
        self.env["HOLD_AFTER"] = stage
        worker = subprocess.Popen(self.command(*(command or ("run", FIRST, "--publish"))), cwd=self.root, env=self.env,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8")
        try:
            deadline = time.monotonic() + 60
            while not (self.directory / "reached").exists():
                if worker.poll() is not None or time.monotonic() >= deadline:
                    worker.kill()
                    self.fail(worker.communicate(timeout=5))
                time.sleep(0.03)
            worker.kill()
            worker.communicate(timeout=5)
            stopped = self.invoke("status")
            task = stopped["tasks"][FIRST]
            self.assertEqual(task["pid"], worker.pid)
            self.assertTrue(task["owner"])
            if stage in ("push", "cleanup"):
                self.assertEqual(task["intent"]["operation"], stage)
                self.assertEqual(self.git("rev-parse", "origin/master"), task["merge_commit"])
                self.assertTrue(active(Path(task["intent"]["log"])))
            else:
                self.assertEqual(task["phase"], "implementation" if stage == "usage" else stage)
        finally:
            (self.directory / "continue").touch()
        log = (task.get("intent") or {}).get("log")
        deadline = time.monotonic() + 10
        while not (self.directory / "released").exists() or (log and active(Path(log))):
            if time.monotonic() >= deadline:
                self.fail(f"{stage} did not exit")
            time.sleep(0.03)
        return stopped

    def resume_twice(self, stopped):
        self.ci.write_text("success")
        batch = stopped["id"]
        result = self.invoke("resume", batch)
        task = result["tasks"][FIRST]
        self.assertEqual(task["phase"], "done", task.get("error"))
        self.assertFalse(task["owner"])
        self.assertEqual(task["rounds"], 1)
        self.assertEqual(self.invoke("resume", batch), result)
        self.assertEqual(self.actions.read_text().splitlines(), ["01 merge", "01 push"])
        self.assertEqual(self.git("rev-parse", "origin/master"), task["merge_commit"])
        self.assertEqual(task["ci"]["checks"]["check"]["head_sha"], task["merge_commit"])
        self.assertEqual(self.git("show", "-s", "--format=%P", task["head_commit"]), task["reviewed_commit"])
        self.assertEqual(self.git("log", "--format=%s", f"{task['base']}..master").splitlines(), [
            "Deliver task", "docs: record Claude review round 1", "Report evidence", "Implement task",
        ])
        return task

    def test_restart_after_implementation_only_fills_the_missing_report(self):
        self.ticket(FIRST)
        self.commit()
        self.remote()
        self.env["TASK_01"] = "partial"
        stopped = self.interrupt("implementation")
        implementation = self.git("rev-parse", stopped["branch"])
        task = self.resume_twice(stopped)
        self.assertEqual(self.git("rev-parse", task["reviewed_commit"] + "^"), implementation)
        self.assertIn(implementation, self.calls()[1][2])
        self.assertEqual([call[0] for call in self.calls()], ["codex", "codex", "claude", "claude", "claude"])

    def interrupted_batch(self):
        self.ticket(FIRST, "Publish: false")
        self.ticket(SECOND, "Priority: 100")
        self.commit()
        self.remote()
        dirt = self.root / "busy"
        dirt.touch()
        self.settings["concurrency"] = {"implementation": 1}
        stopped = self.interrupt("usage", "run", ISSUES, "--publish")
        self.assertEqual(stopped["tasks"][SECOND]["phase"], "environment")
        dirt.unlink()
        return stopped

    def test_restart_isolates_a_conflicting_command_log_without_losing_its_intent(self):
        stopped = self.interrupted_batch()
        intent = stopped["tasks"][FIRST]["intent"]
        log = Path(intent["log"] + ".json")
        metadata = json.loads(log.read_text("utf-8"))
        metadata["sha"] = "0" * 40
        log.write_text(json.dumps(metadata), encoding="utf-8")
        resumed = self.invoke("resume", stopped["id"])
        task = resumed["tasks"][FIRST]
        self.assertEqual(task["phase"], "manual")
        self.assertIn("检查点冲突", task["reason"])
        self.assertEqual(task["intent"], intent)
        self.assertEqual(json.loads(log.read_text("utf-8")), metadata)
        self.assertEqual(resumed["tasks"][SECOND]["phase"], "done")
        self.assertEqual(self.invoke("resume", stopped["id"]), resumed)
        self.assertEqual(len(self.calls()), 1)
        self.assertEqual(self.actions.read_text().splitlines(), ["02 merge", "02 push"])

    def test_restart_accounts_flushed_usage_before_another_model_call(self):
        self.settings["budget"] = {"batch_tokens": 10}
        stopped = self.interrupted_batch()
        log = stopped["tasks"][FIRST]["intent"]["log"]
        self.assertNotIn("usage", json.loads(Path(log + ".json").read_text("utf-8")))
        result = self.invoke("resume", stopped["id"])
        self.assertFalse(self.calls("02"))
        self.assertEqual(result["tasks"][SECOND]["checkpoint"], "implementation")
        task = result["tasks"][FIRST]
        self.assertEqual(task["phase"], "budget")
        self.assertEqual(task["checkpoint"], "review")
        self.assertEqual(task["checks"][0]["code"], 0)
        usage = result["usage"]
        self.assertEqual((usage["calls"], usage["input_tokens"], usage["output_tokens"]), (1, 8, 2))
        self.assertIsNone(usage["cost_usd"])
        self.assertEqual(self.invoke("resume", stopped["id"])["usage"], usage)
        self.assertEqual(len(self.calls()), 1)

    def historical_repair(self):
        self.ticket(FIRST)
        self.commit()
        self.remote("failure")
        original = self.invoke("run", FIRST, "--publish")["tasks"][FIRST]
        self.git("worktree", "remove", original["worktree"])
        self.state = self.directory / "recovered"
        self.env["TASK_01"] = "repair"
        return self.invoke("run", FIRST, "--publish")

    def test_history_timeout_before_repair_preserves_authorization_for_resume(self):
        batch = self.historical_repair()
        tickets = load_tickets(self.root, batch["info"]["base"], FIRST)
        check_output = subprocess.check_output

        def timeout_on_delivery_history(argv, **kwargs):
            if argv[:4] == ["git", "log", "--first-parent", "--format=%H %P"]:
                raise subprocess.TimeoutExpired(argv, 30)
            return check_output(argv, **kwargs)

        with patch("subprocess.check_output", timeout_on_delivery_history):
            result = drive(self.root, Store(self.state), batch["id"], tickets, retry_paths={FIRST})
        waiting = result["tasks"][FIRST]
        self.assertEqual(waiting["phase"], "ci", waiting.get("reason"))
        self.assertTrue(waiting["publish"] and waiting["release_pending"])
        self.assertEqual(waiting["merge_commit"], batch["tasks"][FIRST]["merge_commit"])
        self.assertEqual(waiting["ci"], batch["tasks"][FIRST]["ci"])
        self.assertEqual(self.invoke("status")["tasks"][FIRST]["ci"], waiting["ci"])
        self.assertEqual(self.invoke("retry")["tasks"][FIRST]["phase"], "ci")
        self.assertFalse(Path(waiting["worktree"]).exists())
        self.ci.write_text("pending")
        self.assertEqual(self.invoke("resume")["tasks"][FIRST]["ci"]["state"], "pending")
        self.assertNotIn("reopen", self.actions.read_text())
        self.ci.write_text("failure")
        self.assertEqual(self.invoke("resume")["tasks"][FIRST]["phase"], "reopened")
        fixed = self.invoke("retry")
        self.assertEqual(fixed["tasks"][FIRST]["phase"], "done")
        self.assertEqual(self.invoke("resume"), fixed)
        self.assertEqual(self.actions.read_text().splitlines().count("01 reopen"), 1)

    def test_repeated_history_timeouts_keep_an_interrupted_reopen_and_its_failure(self):
        batch = self.historical_repair()
        tickets = load_tickets(self.root, batch["info"]["base"], FIRST)
        stopped = self.interrupt("repair", "retry", batch["id"])["tasks"][FIRST]
        self.assertEqual(stopped["intent"]["operation"], "reopen")
        self.assertEqual(self.git("rev-parse", stopped["branch"]), stopped["merge_commit"])
        check_output = subprocess.check_output

        def timeout_on_history(argv, **kwargs):
            if argv[:2] == ["git", "log"] and query in argv:
                raise subprocess.TimeoutExpired(argv, 30)
            return check_output(argv, **kwargs)

        for query in ("--format=%H %P", "--format=%H"):
            with patch("subprocess.check_output", timeout_on_history):
                held = drive(self.root, Store(self.state), batch["id"], tickets)["tasks"][FIRST]
            self.assertEqual(held["phase"], "repair", held.get("reason"))
            self.assertTrue(held["publish"] and held["release_pending"])
            self.assertEqual(held["intent"], stopped["intent"])
            self.assertEqual(held["ci"], stopped["ci"])
        fixed = self.invoke("resume")
        self.assertEqual(fixed["tasks"][FIRST]["phase"], "done")
        self.assertEqual(fixed["tasks"][FIRST]["reopened"][0]["ci"], stopped["ci"])
        self.assertEqual(self.invoke("resume"), fixed)
        self.assertEqual(self.actions.read_text().splitlines().count("01 reopen"), 1)

    def test_restart_during_cleanup_rechecks_delivery_before_trusting_done(self):
        self.ticket(FIRST)
        self.commit()
        self.remote("pending")
        self.settings["technicalRetries"] = 0
        pending = self.invoke("run", FIRST, "--publish")
        self.git("push", "origin", pending["branch"])
        self.ci.write_text("success")
        stopped = self.interrupt("cleanup", "resume", pending["id"])
        tickets = load_tickets(self.root, stopped["info"]["base"], FIRST)
        check_output = subprocess.check_output

        def timeout_on_history(argv, **kwargs):
            if argv[:2] == ["git", query]:
                raise subprocess.TimeoutExpired(argv, 30)
            return check_output(argv, **kwargs)

        with (self.root / FIRST).open("a", encoding="utf-8") as card:
            card.write("\n## Implementation Report\n- Checks run: 补录离线验证结果\n")
        self.commit()
        self.git("push", "origin", "master")
        for query in ("log", "show"):
            with patch("subprocess.check_output", timeout_on_history):
                blocked = drive(self.root, Store(self.state), stopped["id"], tickets)["tasks"][FIRST]
            self.assertEqual(blocked["phase"], "ci")
            self.assertTrue(blocked["release_pending"])
            self.assertTrue(blocked["publish"])
            self.assertEqual(blocked["cleanup"], "pending")
            self.assertEqual(blocked["intent"], stopped["tasks"][FIRST]["intent"])
        self.ci.write_text("offline")
        task = self.invoke("resume", stopped["id"])["tasks"][FIRST]
        self.assertEqual(task["phase"], "ci")
        self.assertTrue(task["release_pending"])
        self.ci.write_text("success")
        done = self.invoke("resume", stopped["id"])
        self.assertEqual(done["tasks"][FIRST]["cleanup"], "absent")
        self.assertEqual(done["tasks"][FIRST]["cleanup_attempts"], 1)
        self.assertEqual(self.invoke("resume", stopped["id"]), done)
        self.assertEqual(self.actions.read_text().splitlines(), ["01 merge", "01 push", "01 cleanup"])

    def test_restart_after_review_commit_reuses_the_exact_handoff(self):
        self.ticket(FIRST)
        self.commit()
        self.remote()
        hooks = self.directory / "hooks"
        hooks.mkdir()
        self.git("config", "core.hooksPath", str(hooks))
        self.env.update(HOOK_PYTHON=Path(sys.executable).as_posix(), HOOK_AGENT=self.fake.as_posix(),
                        HOOK_DIR=self.directory.as_posix())
        hook = hooks / "post-commit"
        hook.write_text(
            f"#!/bin/sh\nif grep -q '^Verdict: APPROVED' {FIRST}; then\n"
            '    exec "$HOOK_PYTHON" -B "$HOOK_AGENT" handoff "$HOOK_DIR"\nfi\n',
            encoding="utf-8", newline="\n",
        )
        hook.chmod(0o755)
        stopped = self.interrupt("handoff")
        handoff = self.git("rev-parse", stopped["branch"])
        self.assertFalse(stopped["head_commit"])
        self.assertEqual(self.resume_twice(stopped)["head_commit"], handoff)
        self.assertEqual(len(self.calls()), 4)

    def test_restart_after_push_reconciles_the_remote_before_retrying(self):
        self.ticket(FIRST)
        self.commit()
        self.remote()
        stopped = self.interrupt("push")
        pushed = self.git("rev-parse", "origin/master")
        self.assertEqual(self.resume_twice(stopped)["merge_commit"], pushed)
        self.assertEqual(len(self.calls()), 4)

    def test_rejected_push_retries_the_same_merge_and_keeps_the_diagnostic(self):
        self.ticket(FIRST)
        base = self.commit()
        self.remote()
        self.settings["retryDelay"] = 0
        hook = self.directory / "origin.git" / "hooks" / "pre-receive"
        hook.write_text(
            "#!/bin/sh\nif test ! -f rejected; then\n"
            "    touch rejected\n    echo 'first push rejected' >&2\n    exit 1\nfi\n",
            encoding="utf-8", newline="\n",
        )
        hook.chmod(0o755)
        result = self.invoke("run", FIRST, "--publish")
        task = result["tasks"][FIRST]
        self.assertEqual(task["phase"], "done", task.get("error"))
        failure, = task["failures"]
        self.assertEqual(failure["intent"]["operation"], "push")
        diagnostic = Path(failure["intent"]["log"] + ".stderr.log")
        self.assertIn("first push rejected", diagnostic.read_text("utf-8"))
        self.assertEqual(self.invoke("resume", result["id"]), result)
        self.assertEqual(self.actions.read_text().splitlines(), ["01 merge", "01 push", "01 push"])
        self.assertEqual(self.git("rev-list", "--first-parent", f"{base}..origin/master"), task["merge_commit"])

    def test_restart_during_ci_resumes_only_the_pushed_check(self):
        self.ticket(FIRST)
        self.commit()
        self.remote("pending")
        stopped = self.interrupt("ci")
        pending = self.invoke("resume", stopped["id"])
        task = pending["tasks"][FIRST]
        self.assertEqual(task["phase"], "ci")
        self.assertEqual(task["ci"]["checks"]["check"]["status"], "in_progress")
        self.assertEqual(pending["progress"]["completed"], 0)
        self.assertEqual(self.resume_twice(pending)["merge_commit"], task["merge_commit"])
        self.assertEqual(len(self.calls()), 4)

    def version_ticket(self):
        self.git("config", "core.autocrlf", "true")
        self.ticket(VERSION, "Module: project\nAction: restore-backup\nBlocked by: 无")
        original = self.root / VERSION
        original.write_text(original.read_text("utf-8"), encoding="utf-8", newline="\r\n")
        self.commit()
        self.remote()
        self.settings["retryDelay"] = 0
        self.env["TASK_02"] = "rework"

    def test_version_ticket_keeps_crlf_across_rework_and_publication(self):
        self.version_ticket()
        self.env["REPORT_CRLF"] = "1"
        task = self.invoke("run", VERSION, "--publish")["tasks"][VERSION]
        self.assertEqual(task["phase"], "done", task.get("error"))
        self.assertEqual(task["rounds"], 2)
        self.assertEqual(task["branch"], "codex/project/02-restore-backup")
        content = (Path(task["worktree"]) / VERSION).read_bytes()
        self.assertEqual(content.count(b"## Review "), 2)
        self.assertNotIn(b"\n", content.replace(b"\r\n", b""))
        self.assertEqual(self.git("rev-parse", "origin/master"), task["merge_commit"])

    def test_lf_report_on_crlf_checkout_resumes_only_the_exact_staged_review(self):
        self.version_ticket()
        self.env["REPORT_CRLF"] = "0"
        hooks = self.directory / "hooks"
        hooks.mkdir()
        self.git("config", "core.hooksPath", str(hooks))
        hook = hooks / "pre-commit"
        hook.write_text(
            "#!/bin/sh\nif git diff --cached -U0 | grep -q '^+Verdict: CHANGES REQUESTED'; then\n"
            "    exit 1\nfi\n", encoding="utf-8", newline="\n",
        )
        hook.chmod(0o755)
        stopped = self.invoke("run", VERSION, "--publish")["tasks"][VERSION]
        self.assertEqual(stopped["phase"], "failed")
        self.assertEqual(stopped["checkpoint"], "handoff")
        tree = stopped["worktree"]
        self.assertEqual(self.git("-C", tree, "diff", "--cached", "--name-only", "-z"), VERSION + "\0",
                         stopped["error"])
        hook.unlink()
        card = Path(tree) / VERSION
        staged = card.read_bytes()
        self.assertIn(b"## Implementation Report\n", staged)
        self.assertIn(b"Verdict: CHANGES REQUESTED\r\n", staged)
        card.write_bytes(staged + b"extra")
        self.git("-C", tree, "add", "--", VERSION)
        self.assertEqual(self.invoke("retry")["tasks"][VERSION]["phase"], "failed")
        self.assertEqual(card.read_bytes(), staged + b"extra")
        card.write_bytes(staged)
        self.git("-C", tree, "add", "--", VERSION)
        task = self.invoke("retry")["tasks"][VERSION]
        self.assertEqual(task["phase"], "done", task.get("error"))
        self.assertEqual(task["rounds"], 2)
        self.assertEqual(self.git("show", f"origin/master:{VERSION}").count("## Review "), 2)
