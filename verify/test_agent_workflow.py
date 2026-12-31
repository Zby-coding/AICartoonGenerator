import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from tempfile import TemporaryDirectory
import unittest

from scripts.agent_loop.state import Store


ENTRY = Path(__file__).resolve().parents[1] / "scripts" / "agent.py"
ISSUES = ".scratch/demo/issues"
FIRST = f"{ISSUES}/01-build.md"
SECOND = f"{ISSUES}/02-test.md"


AGENT = r'''
import json
import os
from pathlib import Path
import subprocess
import sys
import time

role, directory, *args = sys.argv[1:]
directory = Path(directory)

def hold_after(stage):
    if os.environ.get("HOLD_AFTER") != stage:
        return
    (directory / "reached").touch()
    deadline = time.monotonic() + 20
    while not (directory / "continue").exists():
        if time.monotonic() > deadline:
            raise TimeoutError(stage)
        time.sleep(0.02)
    (directory / "released").touch()

if role == "handoff":
    hold_after(role)
    raise SystemExit

if role == "gh":
    commit = next(item.split("=")[1] for item in args if item.startswith("head_sha="))
    specific = directory / ("ci-" + commit)
    conclusion = (specific if specific.exists() else directory / "ci").read_text().strip()
    if conclusion == "unavailable":
        print("CI network error", file=sys.stderr)
        (directory / "ci").write_text("success")
        raise SystemExit(1)
    if conclusion == "offline":
        print("CI unavailable", file=sys.stderr)
        raise SystemExit(1)
    workflow = {
        "name": "check", "path": ".github/workflows/check.yml", "workflow_id": 1,
        "event": "push", "head_branch": "master", "head_sha": commit, "id": 30,
        "run_attempt": 1, "status": "in_progress" if conclusion == "pending" else "completed",
        "conclusion": conclusion,
    }
    print(json.dumps([{"total_count": 1, "workflow_runs": [workflow]}]), flush=True)
    if conclusion == "pending":
        hold_after("ci")
    raise SystemExit
prompt = sys.stdin.read()
ticket = next(line[8:] for line in prompt.splitlines() if line.startswith("Ticket: "))
number = Path(ticket).name[:2]
mode = os.environ.get("TASK_" + number)
with (directory / f"{number}.calls").open("a", encoding="utf-8") as output:
    print(json.dumps([role, args, prompt]), file=output)

def git(*args):
    return subprocess.check_output(["git", *args], encoding="utf-8").strip()

if role == "codex":
    if mode == "denied":
        Path("uncommitted.txt").write_text("preserve me")
        print("automatic approval unavailable", file=sys.stderr)
        raise SystemExit(1)
    if mode == "hold":
        deadline = time.monotonic() + 12
        while not (directory / "continue").exists() and time.monotonic() < deadline:
            time.sleep(0.03)
    if mode == "parallel":
        (directory / (number + ".live")).touch()
        deadline = time.monotonic() + 3
        while len(list(directory.glob("*.live"))) < 2:
            if time.monotonic() > deadline:
                (directory / "serialized").touch()
                break
            time.sleep(0.02)
    branch = git("branch", "--show-current")
    path = Path(f"{number}.txt")
    partial = mode in ("partial", "partial-wrong")
    if not partial or not path.exists():
        path.write_text(path.read_text() + "!" if path.exists() else "ok")
        git("add", "--", str(path))
        git("commit", "-qm", "Implement task")
        hold_after("implementation")
        if partial:
            raise SystemExit(1)
    commit = git("rev-parse", "HEAD")
    identity = f"- Branch: {branch}\n- Commit: {commit}"
    if mode == "wrong-branch":
        identity = identity.replace(branch, "codex/demo/00-wrong")
    elif mode == "wrong-sha":
        identity = identity.replace(commit, "0" * 40)
    elif mode == "duplicate-sha":
        identity += "\n- Commit: " + git("rev-parse", "HEAD^")
    elif mode == "stale-sha" and path.read_text() == "ok!":
        identity = f"- 分支：{branch}\n- 修复提交：" + git("rev-parse", "HEAD~2")
    elif mode == "partial-wrong":
        identity = identity.replace(commit, git("rev-parse", "HEAD^"))
    elif mode == "short-sha":
        identity = identity.replace(commit, commit[:12])
    elif mode == "chinese":
        identity = f"- 分支：{branch}\n- 实现提交：{commit}"
    elif mode == "inline-fields":
        identity = f"- Branch: {branch}, Commit: {commit}"
    elif mode == "trailing-field":
        identity += "，已完成"
    if mode in ("extra-code", "stale-parent"):
        path.write_text("unreported")
        git("add", "--", str(path))
        if mode == "stale-parent":
            git("commit", "-qm", "Unreported change")
    newline = "\r\n" if os.environ.get("REPORT_CRLF") == "1" else "\n"
    with Path(ticket).open("a", encoding="utf-8", newline=newline) as card:
        card.write(f"""
## Implementation Report
{identity}
- Changed files: {path}
- Checks run: git diff --check passed
- Risks: local only
- Minimality: one file
- Documentation: ticket
- Media: N/A text only
""")
    git("add", "--", ticket)
    git("commit", "-qm", "Report evidence")
    print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 8, "output_tokens": 2}}), flush=True)
    hold_after("usage")
elif "plan" not in args:
    action = next(line[8:] for line in prompt.splitlines() if line.startswith("Action: "))
    branch = next(line[8:] for line in prompt.splitlines() if line.startswith("Branch: "))
    with (directory / "published").open("a") as actions:
        print(number, action, file=actions)
    if action == "merge":
        git("merge", "-q", "--no-ff", "-m", "Deliver task", branch)
    elif action == "integrate":
        git("merge", "-q", "--no-ff", "-m", "Integrate main", "master")
    elif action == "reopen":
        if mode == "repair" and (directory / "fail-reopen").exists():
            (directory / "fail-reopen").unlink()
            raise SystemExit(1)
        git("merge", "-q", "--ff-only", "master")
        if mode == "repair":
            (directory / "ci").write_text("success")
        hold_after("repair")
    elif action == "push":
        git("push", "origin", "master")
        if mode == "pending-ci":
            (directory / ("ci-" + git("rev-parse", "master"))).write_text("pending")
        hold_after("push")
        if mode == "interrupt-push":
            print("connection lost", file=sys.stderr)
            raise SystemExit(1)
    elif action == "cleanup":
        if (directory / "pending-on-cleanup").exists():
            (directory / "pending-on-cleanup").unlink()
            (directory / "ci").write_text("pending")
            raise SystemExit(1)
        if mode == "cleanup-fails":
            raise SystemExit(1)
        head = git("rev-parse", branch)
        ref = f"refs/heads/{branch}"
        if f"--force-with-lease={ref}:{head}" not in prompt:
            raise ValueError("missing lease")
        git("push", f"--force-with-lease={ref}:{head}", "origin", ":" + ref)
        hold_after("cleanup")
    else:
        raise ValueError(action)
    print(json.dumps({"type": "result", "result": "ok"}))
else:
    body = "Scope: FULL\nStandards: PASS\nSpec: PASS\nAGENT_LOOP_VERDICT: APPROVED"
    if mode == "rate":
        print("429 rate limit", file=sys.stderr)
        raise SystemExit(1)
    if mode == "rework":
        if "## Review" not in Path(ticket).read_text("utf-8"):
            body = """Scope: FULL
Standards: FAIL
Spec: PASS
Non-blocking suggestion: omit-this-suggestion
AGENT_LOOP_BLOCKING_BEGIN
R001 | HIGH | text missing | Q1 | unavailable | Codex
AGENT_LOOP_BLOCKING_END
AGENT_LOOP_VERDICT: CHANGES_REQUESTED"""
        else:
            bad = directory / "bad-fix"
            fix = git("rev-parse", "HEAD^" if bad.exists() else "HEAD~3")
            bad.touch()
            body = f"Verified: R001 | {fix} | PASS | check text succeeded\n" + body
    print(json.dumps({"type": "result", "result": body, "total_cost_usd": 0.2}))
'''


class WorkflowFixture(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="调度 验证 ")
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name).resolve()
        self.root = self.directory / "本地 repo"
        self.root.mkdir()
        self.state = self.directory / "外部 记录"
        self.config = self.directory / "本机 设置.json"
        self.env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                        PYTHONUTF8="1", GIT_TERMINAL_PROMPT="0")
        self.git("init", "-q", "-b", "master")
        self.git("config", "user.name", "Workflow Test")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "core.hooksPath", ".git/hooks")
        self.git("config", "commit.gpgsign", "false")
        self.git("config", "core.autocrlf", "false")
        self.fake = self.directory / "替身 agent.py"
        self.fake.write_text(AGENT, encoding="utf-8")
        self.settings = {"commands": {
            role: [sys.executable, "-B", str(self.fake), role, str(self.directory)]
            for role in ("codex", "claude", "gh")
        }}

    def calls(self, number="01"):
        path = self.directory / f"{number}.calls"
        return [json.loads(line) for line in path.read_text("utf-8").splitlines()] if path.exists() else []

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, env=self.env,
                                       encoding="utf-8", stderr=subprocess.PIPE).strip()

    def ticket(self, path, header="", checks=None):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        if checks is None:
            checks = [["git", "diff", "--check"]]
        target.write_text(f"Status: ready-for-agent\n{header}\nChecks: {json.dumps(checks)}\n"
                          "\n## Comments\n", encoding="utf-8")

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "Publish tasks")
        return self.git("rev-parse", "HEAD")

    def remote(self, status="success"):
        origin = self.directory / "origin.git"
        self.git("init", "-q", "--bare", str(origin))
        self.git("remote", "add", "origin", str(origin))
        self.git("push", "origin", "master")
        self.ci = self.directory / "ci"
        self.ci.write_text(status)
        self.actions = self.directory / "published"

    def command(self, action, *args):
        argv = [sys.executable, ENTRY, action, *args, "--state-dir", self.state]
        if action in ("check", "run"):
            self.config.write_text(json.dumps(self.settings), encoding="utf-8")
            argv.extend(["--config", self.config])
        return argv

    def invoke(self, action, *args, code=0, cwd=None):
        result = subprocess.run(self.command(action, *args), cwd=cwd or self.root, env=self.env,
                                encoding="utf-8", capture_output=True, timeout=180 if os.name == "nt" else 45)
        self.assertEqual(result.returncode, code, result.stderr + result.stdout[:1000])
        return json.loads(result.stdout)


class WorkflowTests(WorkflowFixture):
    def test_check_reads_pinned_tasks_without_creating_state_or_running_commands(self):
        self.ticket(FIRST)
        self.ticket(SECOND, "**Blocked by:** 01")
        base = self.commit()
        self.ticket(FIRST, "Status: done")
        before = self.git("status", "--porcelain")
        result = self.invoke("check", ISSUES)
        self.assertEqual(result["info"]["root"], str(self.root))
        self.assertEqual(result["info"]["target"], "master")
        self.assertEqual(result["info"]["base"], base)
        self.assertEqual(result["ready"], [FIRST])
        self.assertEqual(result["tasks"][SECOND]["phase"], "waiting")
        self.assertFalse(self.state.exists())
        self.assertEqual(self.git("status", "--porcelain"), before)
        self.assertEqual(self.git("branch", "--format=%(refname:short)"), "master")
        self.assertFalse(self.calls())

    def test_run_uses_a_clean_isolated_branch_and_stops_at_a_verified_handoff(self):
        self.ticket(FIRST, checks=[["git", "diff", "--check"], ["git", "ls-files", "--error-unmatch", "01.txt"]])
        base = self.commit()
        report = self.invoke("run", FIRST)
        self.assertEqual(report["status"], "approved", report["tasks"])
        task = report["tasks"][FIRST]
        self.assertEqual(task["phase"], "approved")
        self.assertFalse(task["owner"])
        self.assertEqual(task["rounds"], 1)
        self.assertEqual(report["usage"]["calls"], 2)
        self.assertEqual(task["base"], base)
        self.assertEqual(self.git("rev-parse", "master"), base)
        self.assertEqual(self.git("rev-parse", task["branch"]), task["head_commit"])
        self.assertEqual(self.git("show", "-s", "--format=%P", task["head_commit"]), task["reviewed_commit"])
        self.assertEqual([check["sha"] for check in task["checks"]], [task["reviewed_commit"]] * 2)
        implementation, review = self.calls()
        self.assertEqual(implementation[1][:2], ["exec", "--json"])
        self.assertIn("--approve-for-me", implementation[1])
        self.assertNotIn("--sandbox", implementation[1])
        self.assertNotIn("--dangerously-bypass-approvals-and-sandbox", implementation[1])
        self.assertNotIn("danger-full-access", implementation[1])
        self.assertEqual(review[1], ["-p", "--output-format", "json", "--permission-mode", "plan"])
        self.assertIn(task["reviewed_commit"], review[2])
        self.assertIn("Scope: FULL", review[2])
        output = self.state / report["id"]
        self.assertEqual(json.loads((output / "result.json").read_text("utf-8")), report)
        self.assertIn(FIRST, (output / "report.md").read_text("utf-8"))
        self.assertEqual(self.invoke("status", cwd=task["worktree"]), report)

    def test_first_line_bom_preserves_publish_restrictions(self):
        for path, field in ((FIRST, "Publish: false"), (SECOND, "**Authorization:** review-only")):
            self.ticket(path)
            card = self.root / path
            card.write_text(field + "\n" + card.read_text("utf-8"), encoding="utf-8-sig")
        self.commit()
        self.remote()
        plan = self.invoke("check", ISSUES, "--publish")
        self.assertEqual(plan["ready"], [FIRST, SECOND])
        self.assertEqual([task["publish"] for task in plan["tasks"].values()], [False, False])
        self.assertFalse(self.state.exists())

    def test_overrides_require_local_permission_and_publish_checks_release_tools(self):
        project = self.root / "scripts" / "agent.json"
        project.parent.mkdir()
        project.write_text(json.dumps({"models": {"default": {"model": "project"}},
                                       "allowedModels": ["project"]}), encoding="utf-8")
        self.ticket(FIRST)
        self.ticket(SECOND, "Authorization: review-only")
        self.commit()
        self.remote()
        plan = self.invoke("check", ISSUES)
        self.assertEqual(plan["ready"], [])
        self.assertIn("project", plan["tasks"][FIRST]["reason"])
        self.settings.update(allowedModels=["project"], models={"release": {"model": "publisher"}})
        self.assertEqual(self.invoke("check", ISSUES)["ready"], [FIRST, SECOND])
        plan = self.invoke("check", ISSUES, "--publish")
        self.assertEqual(plan["ready"], [SECOND])
        self.assertIn("publisher", plan["tasks"][FIRST]["reason"])
        self.settings["allowedModels"].append("publisher")
        self.settings["commands"]["gh"] = ["missing-gh-for-test"]
        plan = self.invoke("check", ISSUES, "--publish")
        self.assertEqual(plan["ready"], [SECOND])
        self.assertIn("missing-gh-for-test", plan["tasks"][FIRST]["reason"])
        self.assertFalse(self.state.exists())
        before = self.invoke("run", FIRST)
        after = self.invoke("run", FIRST, "--publish")
        self.assertEqual(before["id"], after["id"])
        self.assertFalse(after["tasks"][FIRST]["publish"])
        self.assertIn("missing-gh-for-test", after["tasks"][FIRST]["reason"])
        self.assertFalse(self.actions.exists())

    def test_model_flags_cannot_bypass_role_configuration_in_local_prefixes(self):
        self.ticket(FIRST)
        self.commit()
        for role, flags in (("claude", ["--model", "demo"]), ("codex", ["--model=demo"]),
                            ("codex", ["-m", "demo"]), ("codex", ["-mdemo"]),
                            ("codex", ["-c", 'model="demo"']), ("codex", ["--config=model=demo"]),
                            ("codex", ["-cmodel = 'demo'"]), ("claude", ["--fallback-model=demo"])):
            with self.subTest(role=role, flags=flags):
                prefix = self.settings["commands"][role]
                self.settings["commands"][role] = prefix + flags
                try:
                    self.assertIn("模型", self.invoke("check", FIRST, code=2)["error"])
                finally:
                    self.settings["commands"][role] = prefix
        self.settings["commands"]["codex"].extend(["-c", "color=false"])
        self.assertEqual(self.invoke("check", FIRST)["ready"], [FIRST])
        self.assertFalse(self.state.exists())

    def test_committed_project_defaults_local_roles_and_task_model_permissions(self):
        project = self.root / "scripts" / "agent.json"
        project.parent.mkdir()
        project.write_text(json.dumps({
            "models": {"default": {"model": "default", "effort": "low"},
                       "review": {"effort": "medium"}},
            "publish": True, "commands": {"codex": ["untrusted"]},
        }), encoding="utf-8")
        self.settings.update(models={"implementation": {"model": "implementation", "effort": "high"}},
                             allowedModels=["demo", "default", "implementation"], publish=True)
        self.ticket(FIRST, "Model: demo")
        self.ticket(SECOND, "Model: paid")
        self.ticket(f"{ISSUES}/03-human.md", "Platform: unknown-os")
        self.ticket(f"{ISSUES}/04-verify.md", checks=[])
        self.ticket(f"{ISSUES}/05-limited.md", "**Publish:** false")
        self.commit()
        project.write_text("{}", encoding="utf-8")
        plan = self.invoke("check", ISSUES)
        self.assertEqual(plan["ready"], [FIRST, f"{ISSUES}/05-limited.md"])
        self.assertIn("paid", plan["tasks"][SECOND]["reason"])
        self.assertIn("Checks", plan["tasks"][f"{ISSUES}/04-verify.md"]["reason"])
        self.assertFalse(self.invoke("check", ISSUES, "--publish")["tasks"][f"{ISSUES}/05-limited.md"]["publish"])
        report = self.invoke("run", FIRST, "--max-rounds", "2")
        self.assertFalse(report["info"]["publish"])
        self.assertEqual(report["info"]["max_rounds"], 2)
        implementation, review = self.calls()
        self.assertIn("demo", implementation[1])
        self.assertIn('model_reasoning_effort="high"', implementation[1])
        self.assertIn("demo", review[1])
        self.assertIn("medium", review[1])
        self.assertEqual(report["tasks"][FIRST]["phase"], "approved")
        self.assertFalse(report["tasks"][FIRST]["publish"])
        self.state = self.root / "state"
        self.assertIn("error", self.invoke("run", SECOND, code=2))
        self.assertFalse((self.root / "state").exists())

    def test_report_binds_one_implementation_commit_to_this_branch_and_round(self):
        modes = ("wrong-branch", "wrong-sha", "duplicate-sha", "stale-sha", "partial-wrong",
                 "chinese", "short-sha", "extra-code", "stale-parent", "inline-fields", "trailing-field")
        for index, mode in enumerate(modes, 1):
            path = f"{ISSUES}/{index:02}-{mode}.md"
            checks = None
            if mode == "stale-sha":
                checks = [[sys.executable, "-B", "-c", "from pathlib import Path; assert Path('04.txt').read_text() == 'ok!'"]]
            self.ticket(path, checks=checks)
            self.env[f"TASK_{index:02}"] = mode
        self.commit()
        tasks = self.invoke("run", ISSUES)["tasks"]
        for index, mode in enumerate(modes, 1):
            with self.subTest(mode=mode):
                task = tasks[f"{ISSUES}/{index:02}-{mode}.md"]
                if mode == "chinese":
                    self.assertEqual(task["phase"], "approved", task.get("error"))
                    continue
                self.assertEqual(task["phase"], "failed")
                self.assertIn("报告", task["error"])
                self.assertEqual(task["rounds"], 0)
                self.assertEqual(len(task["checks"]), int(mode == "stale-sha"))
                self.assertNotIn("claude", [call[0] for call in self.calls(f"{index:02}")])

    def test_rework_requires_a_real_fix_from_this_round_and_only_counts_valid_decisions(self):
        self.ticket(FIRST)
        self.commit()
        self.env["TASK_01"] = "rework"
        self.settings["retryDelay"] = 0
        report = self.invoke("run", FIRST, "--max-rounds", "2")
        task = report["tasks"][FIRST]
        self.assertEqual(task["phase"], "approved", task)
        self.assertEqual(task["rounds"], 2)
        self.assertEqual(len(task["history"]), 2)
        first, last = task["history"]
        self.assertIn("omit-this-suggestion", first["text"])
        self.assertEqual(last["verified"]["R001"]["commit"], self.git("rev-parse", task["reviewed_commit"] + "^"))
        calls = self.calls()
        self.assertEqual([item[0] for item in calls], ["codex", "claude", "codex", "claude", "claude"])
        self.assertIn("R001 | HIGH", calls[2][2])
        self.assertNotIn("omit-this-suggestion", calls[2][2])
        self.assertIn("R001 | HIGH", calls[3][2])
        self.assertEqual(report["usage"]["calls"], 5)
        self.assertEqual(len(task["failures"]), 1)

    def test_parallel_implementation_isolates_exhausted_rate_limits_and_waiting_dependencies(self):
        self.ticket(FIRST)
        self.ticket(SECOND)
        third = f"{ISSUES}/03-fail.md"
        fourth = f"{ISSUES}/04-next.md"
        self.ticket(third)
        self.ticket(fourth, "Blocked by: 03")
        self.commit()
        self.env.update(TASK_01="parallel", TASK_02="parallel", TASK_03="rate")
        self.settings["retryDelay"] = 0
        report = self.invoke("run", ISSUES)
        self.assertFalse((self.directory / "serialized").exists())
        self.assertEqual(report["tasks"][FIRST]["phase"], "approved")
        self.assertEqual(report["tasks"][SECOND]["phase"], "approved")
        failed = report["tasks"][third]
        self.assertEqual(failed["phase"], "failed")
        self.assertEqual(failed["rounds"], 0)
        self.assertEqual(failed["usage"]["calls"], 5)
        self.assertEqual(len(failed["failures"]), 4)
        self.assertIn("429", failed["error"])
        self.assertFalse(failed["owner"])
        self.assertEqual(report["tasks"][fourth]["phase"], "waiting")
        self.assertFalse(self.calls("04"))

    def test_failed_independent_check_requires_new_evidence_before_review(self):
        check = [sys.executable, "-B", "-c",
                 "from pathlib import Path; assert Path('01.txt').read_text() == 'ok!'"]
        self.ticket(FIRST, checks=[check])
        self.ticket(SECOND, checks=[[sys.executable, "-B", "-c", "raise SystemExit(7)"]])
        self.commit()
        report = self.invoke("run", ISSUES)
        first = report["tasks"][FIRST]
        self.assertEqual(first["phase"], "approved", first.get("error"))
        self.assertEqual([item["code"] for item in first["checks"]], [1, 0])
        self.assertEqual(first["checks"][0]["argv"], check)
        self.assertNotEqual(first["checks"][0]["sha"], first["reviewed_commit"])
        self.assertEqual([item[0] for item in self.calls()], ["codex", "codex", "claude"])
        self.assertIn("AssertionError", self.calls()[1][2])
        stalled = report["tasks"][SECOND]
        self.assertEqual(stalled["phase"], "failed")
        self.assertEqual(len(stalled["checks"]), 3)
        self.assertEqual(stalled["rounds"], 0)
        self.assertEqual(stalled["usage"]["calls"], 3)

    def start_held(self):
        self.env["TASK_01"] = "hold"
        worker = subprocess.Popen(self.command("run", FIRST), cwd=self.root, env=self.env,
                                  encoding="utf-8", stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(worker.communicate, timeout=20)
        self.addCleanup((self.directory / "continue").touch)
        deadline = time.monotonic() + 10
        while not self.calls():
            if worker.poll() is not None or time.monotonic() > deadline:
                self.fail(worker.communicate())
            time.sleep(0.03)
        return worker

    def test_implementation_reserves_file_aliases_ports_and_outputs_but_not_gpu(self):
        self.settings["resources"] = ["port:8081", "output:build", "gpu:0"]
        self.ticket(FIRST, 'Files: ["src/app.py"]\nResources: ["port:8081","output:build","gpu:0"]')
        self.ticket(SECOND, 'Files: ["./src/app.py"]')
        self.ticket(f"{ISSUES}/03-port.md", 'Resources: ["port:8081"]')
        self.ticket(f"{ISSUES}/04-build.md", 'Resources: ["output:build"]')
        self.ticket(f"{ISSUES}/05-alias.md", 'Files: ["SRC/sub/../app.py"]')
        self.commit()
        worker = self.start_held()
        live = self.invoke("status")["tasks"][FIRST]
        other = self.invoke("run", ISSUES)
        (self.directory / "continue").touch()
        output, errors = worker.communicate(timeout=20)
        self.assertEqual(worker.returncode, 0, errors)
        self.assertEqual(json.loads(output)["status"], "approved")
        self.assertEqual(other["usage"]["calls"], 0)
        self.assertCountEqual(live["resources"], ["file:src/app.py", "port:8081", "output:build"])
        self.assertIn("禁止自行运行需要额外资源的检查", self.calls()[0][2])

    def test_pause_and_stop_keep_live_owner_then_resume_only_remaining_stages(self):
        self.ticket(FIRST)
        self.commit()
        worker = self.start_held()
        live = self.invoke("status")
        batch = live["id"]
        self.assertEqual(live["progress"]["running"], 1)
        self.assertEqual(self.invoke("pause", batch)["control"], "pause")
        self.assertEqual(self.invoke("stop")["control"], "stop")
        (self.directory / "continue").touch()
        output, errors = worker.communicate(timeout=10)
        self.assertEqual(worker.returncode, 0, errors)
        stopped = json.loads(output)
        self.assertEqual(stopped["tasks"][FIRST]["phase"], "testing")
        self.assertFalse(stopped["tasks"][FIRST]["owner"])
        self.assertEqual(self.invoke("resume", batch)["status"], "approved")
        again = self.invoke("retry", batch)
        self.assertEqual(again["usage"]["calls"], 2)
        self.assertEqual(self.invoke("report", batch), again)
        self.assertEqual([item[0] for item in self.calls()], ["codex", "claude"])

    def test_budget_stops_new_model_calls_but_keeps_check_and_usage(self):
        self.settings["budget"] = {"batch_tokens": 10}
        self.ticket(FIRST)
        self.commit()
        report = self.invoke("run", FIRST)
        self.assertEqual(report["usage"]["calls"], 1)
        self.assertEqual(report["tasks"][FIRST]["checks"][0]["code"], 0)
        self.assertIn("预算", report["tasks"][FIRST]["reason"])
        self.assertEqual(self.invoke("resume")["usage"]["calls"], 1)
        self.assertEqual(self.invoke("retry")["usage"]["calls"], 1)

    def test_interrupted_implementation_recovers_its_commit_without_restarting_the_agent(self):
        self.ticket(FIRST)
        self.commit()
        worker = self.start_held()
        batch = self.invoke("status")["id"]
        worker.kill()
        worker.communicate(timeout=5)
        try:
            active = self.invoke("resume", batch)["tasks"][FIRST]
            self.assertTrue(active["owner"])
            self.assertEqual(self.invoke("check", FIRST)["ready"], [])
            duplicate = self.invoke("run", FIRST)
            self.assertEqual(duplicate["id"], batch)
        finally:
            (self.directory / "continue").touch()
        deadline = time.monotonic() + 10
        while True:
            report = self.invoke("resume", batch)
            if not report["tasks"][FIRST]["owner"] or time.monotonic() > deadline:
                break
            time.sleep(0.05)
        self.assertEqual(report["status"], "approved", report["tasks"][FIRST].get("error"))
        self.assertEqual(report["usage"]["calls"], 2)
        self.assertEqual(self.invoke("resume", batch)["head_commit"], report["head_commit"])
        self.assertEqual(self.invoke("run", FIRST)["head_commit"], report["head_commit"])
        self.assertEqual([item[0] for item in self.calls()], ["codex", "claude"])

    def test_explicit_publish_reuses_approval_and_confirms_the_exact_merge(self):
        self.ticket(FIRST)
        base = self.commit()
        self.remote()
        approved = self.invoke("run", FIRST)
        self.assertFalse(self.actions.exists())
        report = self.invoke("run", FIRST, "--publish")
        task = report["tasks"][FIRST]
        self.assertEqual(task["phase"], "done", task.get("error"))
        self.assertEqual(task["head_commit"], approved["head_commit"])
        self.assertEqual(self.actions.read_text().splitlines(), ["01 merge", "01 push"])
        self.assertEqual(self.git("rev-parse", "origin/master"), task["merge_commit"])
        self.assertEqual(self.git("show", "-s", "--format=%P", "master"), base + " " + task["head_commit"])
        self.assertEqual(task["ci"]["checks"]["check"]["head_sha"], task["merge_commit"])
        self.assertFalse(task["release_pending"])
        self.assertEqual(self.invoke("resume")["progress"]["completed"], 1)
        self.assertEqual(len(self.calls()), 4)

    def test_pending_ci_holds_publication_then_rechecks_integration_and_unlocks_latest_base(self):
        third = f"{ISSUES}/03-next.md"
        self.ticket(FIRST)
        self.ticket(SECOND)
        self.ticket(third, "Blocked by: 01 AND 02")
        base = self.commit()
        self.remote("pending")
        pending = self.invoke("run", ISSUES, "--publish")
        tasks = pending["tasks"]
        released, waiting = sorted([FIRST, SECOND], key=lambda path: not tasks[path]["release_pending"])
        self.assertEqual(tasks[released]["phase"], "ci", tasks[released].get("error"))
        self.assertTrue(tasks[released]["release_pending"])
        self.assertEqual(tasks[waiting]["phase"], "approved")
        self.assertEqual(tasks[waiting]["base"], base)
        self.assertFalse(self.calls("03"))
        self.assertEqual(self.invoke("resume")["tasks"][released]["merge_commit"], tasks[released]["merge_commit"])
        self.assertEqual(len(self.actions.read_text().splitlines()), 2)
        self.ci.write_text("success")
        finished = self.invoke("resume")
        updated = finished["tasks"][waiting]
        self.assertEqual(updated["phase"], "done", updated.get("error"))
        self.assertEqual(updated["base"], tasks[released]["merge_commit"])
        self.assertEqual(updated["rounds"], 2)
        self.assertEqual(len(updated["history"]), 2)
        self.assertNotEqual(updated["reviewed_commit"], tasks[waiting]["reviewed_commit"])
        self.assertEqual(updated["checks"][-1]["sha"], updated["reviewed_commit"])
        self.assertEqual(finished["tasks"][third]["base"], updated["merge_commit"])
        self.assertEqual(finished["progress"]["completed"], 3)
        self.assertEqual([line.split()[1] for line in self.actions.read_text().splitlines()],
                         ["merge", "push", "integrate", "merge", "push", "merge", "push"])

    def test_publication_requires_clean_current_mainline_even_from_a_linked_tree(self):
        self.ticket(FIRST)
        self.ticket(SECOND, "Publish: false")
        base = self.commit()
        self.remote()
        linked = self.directory / "另一个 tree"
        self.git("worktree", "add", "-q", "-b", "other", str(linked), base)
        dirty = self.root / "local.txt"
        dirty.write_text("edit")
        plan = self.invoke("check", FIRST, "--publish", cwd=linked)
        self.assertFalse(plan["ready"])
        self.assertIn("Dirty", plan["tasks"][FIRST]["reason"])
        self.commit()
        refused = self.invoke("run", FIRST, "--publish", cwd=linked)
        self.assertIn("origin/master", refused["tasks"][FIRST]["reason"])
        self.assertFalse(self.calls())
        self.git("push", "origin", "master")
        limited = self.invoke("run", SECOND, "--publish", cwd=linked)
        self.assertEqual(limited["tasks"][SECOND]["phase"], "approved")
        self.assertFalse(self.actions.exists())
        report = self.invoke("run", FIRST, "--publish", cwd=linked)
        self.assertEqual(report["tasks"][FIRST]["phase"], "done")
        self.assertEqual(self.git("-C", str(linked), "rev-parse", "HEAD"), base)

    def test_unavailable_approval_preserves_the_worktree_and_forbids_bypass(self):
        self.ticket(FIRST)
        self.commit()
        self.env["TASK_01"] = "denied"
        report = self.invoke("run", FIRST)
        task = report["tasks"][FIRST]
        self.assertEqual(task["phase"], "failed")
        self.assertIn("approval unavailable", task["error"])
        self.assertEqual((Path(task["worktree"]) / "uncommitted.txt").read_text(), "preserve me")
        self.assertEqual(self.invoke("resume")["usage"]["calls"], 1)
        self.assertIn("git add --", self.calls()[0][2])
        self.settings["commands"]["codex"].append("--dangerously-bypass-approvals-and-sandbox")
        self.assertIn("error", self.invoke("check", FIRST, code=2))

    def test_retry_never_resumes_stopped_paused_or_failure_free_publication(self):
        self.ticket(FIRST)
        self.ticket(SECOND)
        self.commit()
        self.remote("pending")
        waiting = self.invoke("run", ISSUES, "--publish")
        self.assertCountEqual([task["phase"] for task in waiting["tasks"].values()], ["ci", "approved"])
        self.ci.write_text("success")
        for control in ("run", "pause", "stop"):
            with self.subTest(control=control):
                if control != "run":
                    waiting = self.invoke(control)
                self.assertEqual(self.invoke("retry")["control"], control)
                self.assertEqual(self.invoke("status")["usage"], waiting["usage"])
                self.assertEqual(len(self.actions.read_text().splitlines()), 2)

    def test_retry_only_advances_the_failed_card_and_newly_unblocked_dependents(self):
        self.ticket(FIRST)
        self.ticket(SECOND)
        self.commit()
        self.remote("failure")
        waiting = self.invoke("run", ISSUES, "--publish")
        self.assertCountEqual([task["phase"] for task in waiting["tasks"].values()], ["reopened", "approved"])
        self.ci.write_text("success")
        result = self.invoke("retry")
        self.assertCountEqual([task["phase"] for task in result["tasks"].values()], ["done", "approved"])
        self.assertEqual(len(self.actions.read_text().splitlines()), 2)
        self.assertEqual(self.invoke("resume")["progress"]["completed"], 2)

    def test_failed_ci_preserves_gate_and_reopens_the_same_branch_with_a_new_review(self):
        self.ticket(FIRST)
        self.ticket(SECOND, "Blocked by: 01")
        self.commit()
        self.remote("failure")
        failed = self.invoke("run", ISSUES, "--publish")
        original = failed["tasks"][FIRST]
        self.assertEqual(original["phase"], "reopened")
        self.assertTrue(original["release_pending"])
        self.assertEqual(original["ci"]["checks"]["check"]["conclusion"], "failure")
        self.assertFalse(self.calls("02"))
        self.assertEqual(self.invoke("resume")["tasks"][FIRST]["phase"], "reopened")
        self.env["TASK_01"] = "repair"
        repaired = self.invoke("retry")
        task = repaired["tasks"][FIRST]
        self.assertEqual(task["phase"], "done", task.get("error"))
        self.assertEqual(task["rounds"], 2)
        self.assertEqual(task["base"], original["merge_commit"])
        self.assertEqual(task["reopened"][0]["ci"], original["ci"])
        self.assertEqual(task["worktree"], original["worktree"])
        self.assertNotEqual(task["merge_commit"], original["merge_commit"])
        self.assertFalse(task["release_pending"])
        self.assertEqual(repaired["tasks"][SECOND]["base"], task["merge_commit"])
        self.assertEqual(repaired["progress"]["completed"], 2)
        self.assertEqual(self.invoke("resume")["usage"], repaired["usage"])

    def test_single_card_rescans_external_dependency_and_preserves_historical_approval(self):
        self.ticket(FIRST)
        self.ticket(SECOND, "Blocked by: 01")
        self.commit()
        self.remote()
        waiting = self.invoke("run", SECOND)
        self.assertEqual(waiting["tasks"][SECOND]["phase"], "waiting")
        self.assertEqual(list(waiting["tasks"]), [SECOND])
        delivered = self.invoke("run", FIRST, "--publish")["tasks"][FIRST]
        ready = self.invoke("check", SECOND)
        self.assertEqual(ready["ready"], [SECOND])
        report = self.invoke("resume", waiting["id"])
        self.assertEqual(report["status"], "approved")
        self.assertEqual(report["base_commit"], delivered["merge_commit"])
        self.state = self.directory / "另一台机器"
        history = self.invoke("run", FIRST)
        self.assertEqual(history["tasks"][FIRST]["phase"], "done")
        self.assertEqual(history["tasks"][FIRST]["merge_commit"], delivered["merge_commit"])
        self.assertEqual(history["usage"]["calls"], 0)
        self.assertEqual(len(self.calls()), 4)

    def test_missing_environment_can_resume_but_an_unowned_branch_stays_blocked(self):
        self.ticket(FIRST)
        self.ticket(SECOND)
        base = self.commit()
        self.git("branch", "codex/demo/02-test", base)
        binary = self.directory / ("python.cmd" if os.name == "nt" else "python")
        self.settings["commands"]["codex"][0] = str(binary)
        waiting = self.invoke("run", ISSUES)
        self.assertEqual(waiting["tasks"][FIRST]["phase"], "environment")
        self.assertIn("codex/demo/02-test", waiting["tasks"][SECOND]["reason"])
        self.assertFalse(self.calls())
        if os.name == "nt":
            binary.write_text(f'@"{sys.executable}" %*\n', encoding="utf-8")
        else:
            binary.symlink_to(sys.executable)
        resumed = self.invoke("resume")
        self.assertEqual(resumed["tasks"][FIRST]["phase"], "approved")
        self.assertFalse(self.calls("02"))
        self.assertEqual(self.git("rev-parse", "codex/demo/02-test"), base)

    def test_interruption_before_report_only_requests_the_missing_evidence(self):
        self.ticket(FIRST)
        self.commit()
        self.env["TASK_01"] = "partial"
        result = self.invoke("run", FIRST)
        self.assertEqual(result["status"], "approved", result.get("error"))
        self.assertIn("仅补", self.calls()[1][2])
        self.assertIn(self.git("rev-parse", result["reviewed_commit"] + "^"), self.calls()[1][2])
        self.assertEqual(self.git("show", f"{result['head_commit']}:01.txt"), "ok")

    def test_old_report_or_unbound_approval_requires_manual_verification_without_an_agent(self):
        self.ticket(FIRST)
        self.ticket(SECOND)
        with (self.root / FIRST).open("a", encoding="utf-8") as card:
            card.write("\n## Implementation Report — 一轮\n- Commit: abc1234\n")
        with (self.root / SECOND).open("a", encoding="utf-8") as card:
            card.write("\n## Claude Review\nVerdict: APPROVED\n")
        self.commit()
        self.assertEqual(self.invoke("check", ISSUES)["ready"], [])
        report = self.invoke("run", ISSUES)
        for task in report["tasks"].values():
            self.assertEqual(task["phase"], "manual")
            self.assertIn("Claude", task["reason"])
        self.assertEqual(self.invoke("retry")["usage"]["calls"], 0)
        self.assertEqual(self.git("branch", "--format=%(refname:short)"), "master")

    def test_check_that_moves_the_candidate_cannot_reach_review(self):
        self.ticket(FIRST, checks=[["git", "commit", "--allow-empty", "-m", "unexpected"]])
        self.commit()
        report = self.invoke("run", FIRST)
        self.assertEqual(report["tasks"][FIRST]["phase"], "failed")
        self.assertEqual([item[0] for item in self.calls()], ["codex"])
        self.assertEqual(report["rounds"], 0)
        self.assertEqual(self.invoke("resume")["usage"]["calls"], 1)

    def test_exhausted_cleanup_stays_manual_even_on_explicit_retry(self):
        self.ticket(FIRST)
        self.commit()
        self.remote("pending")
        self.settings.update(technicalRetries=1, retryDelay=0)
        self.env["TASK_01"] = "cleanup-fails"
        pending = self.invoke("run", FIRST, "--publish")
        self.git("push", "origin", pending["branch"])
        self.ci.write_text("success")
        result = self.invoke("resume")
        task = result["tasks"][FIRST]
        self.assertEqual((task["phase"], task["cleanup"]), ("done", "manual"))
        self.assertIn("Claude", task["reason"])
        self.assertEqual(self.invoke("retry")["usage"], result["usage"])
        self.assertEqual(self.actions.read_text().splitlines(), ["01 merge", "01 push", "01 cleanup", "01 cleanup"])

    def test_cleanup_attempts_survive_a_pending_ci_postcheck(self):
        self.ticket(FIRST)
        self.commit()
        self.remote("pending")
        self.settings.update(technicalRetries=1, retryDelay=0)
        self.env["TASK_01"] = "cleanup-fails"
        pending = self.invoke("run", FIRST, "--publish")
        self.git("push", "origin", pending["branch"])
        (self.directory / "pending-on-cleanup").touch()
        self.ci.write_text("success")
        self.assertEqual(self.invoke("resume")["tasks"][FIRST]["phase"], "ci")
        self.ci.write_text("success")
        done = self.invoke("resume")["tasks"][FIRST]
        self.assertEqual((done["phase"], done["cleanup"]), ("done", "manual"))
        self.invoke("retry")
        self.assertEqual(self.actions.read_text().splitlines().count("01 cleanup"), 2)

    def test_legacy_cleanup_counts_prior_calls_for_the_same_delivery_before_ci_changes(self):
        self.ticket(FIRST)
        self.commit()
        self.remote("pending")
        self.settings.update(technicalRetries=0, retryDelay=0)
        self.env["TASK_01"] = "cleanup-fails"
        pending = self.invoke("run", FIRST, "--publish")
        self.git("push", "origin", pending["branch"])
        self.ci.write_text("success")
        self.invoke("resume")
        saved = Store(self.state, readonly=True).read(pending["id"])
        task = saved["tasks"][FIRST]
        self.assertEqual(task.pop("cleanup_attempts"), 1)
        failure, = task["failures"]
        self.assertEqual(failure["intent"]["sha"], task["merge_commit"])
        older = {**failure["intent"], "sha": task["base"], "log": "previous"}
        task["failures"] = [{**failure, "intent": older}, failure, failure]
        task.update(cleanup="pending", error=None)
        saved["info"]["config"]["technicalRetries"] = 1
        self.state = self.directory / "legacy"
        Store(self.state).create(saved["id"], saved["info"], saved["tasks"])
        (self.directory / "pending-on-cleanup").touch()
        self.assertEqual(self.invoke("resume")["tasks"][FIRST]["phase"], "ci")
        self.ci.write_text("success")
        done = self.invoke("resume")
        self.assertEqual(done["tasks"][FIRST]["cleanup"], "manual")
        self.assertEqual(self.invoke("retry"), done)
        self.assertEqual(self.actions.read_text().splitlines().count("01 cleanup"), 2)

    def test_cleanup_failure_leaves_delivery_done_and_retry_only_checks_the_exact_task_ref(self):
        self.ticket(FIRST)
        self.commit()
        self.remote("pending")
        pending = self.invoke("run", FIRST, "--publish")
        branch = pending["branch"]
        self.git("push", "origin", f"master:refs/heads/{branch}")
        self.ci.write_text("success")
        result = self.invoke("resume")
        task = result["tasks"][FIRST]
        self.assertEqual(task["phase"], "done")
        self.assertEqual(task["cleanup"], "failed")
        self.assertIn("moved", task["reason"])
        self.assertFalse(task["release_pending"])
        self.assertEqual(len(self.calls()), 4)
        self.git("push", "origin", "--delete", branch)
        self.git("push", "origin", branch)
        cleaned = self.invoke("retry")
        self.assertEqual(cleaned["tasks"][FIRST]["cleanup"], "absent")
        self.assertEqual(self.git("ls-remote", "origin", f"refs/heads/{branch}"), "")
        self.assertEqual(self.actions.read_text().splitlines(), ["01 merge", "01 push", "01 cleanup"])
        self.assertEqual(self.invoke("retry")["usage"]["calls"], 5)

    def test_batch_publish_keeps_the_original_claim_with_a_waiting_dependency(self):
        self.ticket(FIRST)
        self.ticket(SECOND, "Blocked by: 01\nAuthorization: review-only")
        self.commit()
        self.remote()
        before = self.invoke("run", ISSUES)
        self.assertEqual(before["tasks"][FIRST]["phase"], "approved")
        self.assertEqual(before["tasks"][SECOND]["phase"], "waiting")
        after = self.invoke("run", ISSUES, "--publish")
        self.assertEqual(after["id"], before["id"])
        self.assertEqual(after["tasks"][FIRST]["phase"], "done")
        self.assertEqual(after["tasks"][SECOND]["phase"], "approved")
        self.assertEqual(after["tasks"][FIRST]["head_commit"], before["tasks"][FIRST]["head_commit"])
        self.assertEqual(self.actions.read_text().splitlines(), ["01 merge", "01 push"])

    def test_ci_connection_retry_preserves_the_pushed_merge_and_the_diagnostic(self):
        self.ticket(FIRST)
        self.commit()
        self.remote("unavailable")
        self.settings["retryDelay"] = 0
        report = self.invoke("run", FIRST, "--publish")
        task = report["tasks"][FIRST]
        self.assertEqual(task["phase"], "done", task.get("error"))
        self.assertEqual(self.actions.read_text().splitlines(), ["01 merge", "01 push"])
        self.assertIn("CI network error", task["failures"][0]["reason"])
        self.assertEqual(task["failures"][0]["phase"], "ci")
        self.assertEqual(task["ci"]["merge_commit"], task["merge_commit"])

    def test_rescanning_a_batch_does_not_steal_a_single_task_or_lose_its_later_delivery(self):
        self.ticket(FIRST)
        self.ticket(SECOND, "Blocked by: 01")
        self.commit()
        self.remote("pending")
        original = self.invoke("run", FIRST, "--publish")
        other = self.invoke("run", ISSUES)
        self.assertEqual(other["tasks"][FIRST]["batch_id"], original["id"])
        self.assertFalse(self.calls("02"))
        self.ci.write_text("success")
        self.invoke("resume", original["id"])
        resumed = self.invoke("resume", other["id"])
        self.assertEqual(resumed["tasks"][SECOND]["phase"], "approved")
        self.assertEqual(resumed["tasks"][SECOND]["base"], original["tasks"][FIRST]["merge_commit"])
        self.ci.write_text("pending")
        self.assertEqual(self.invoke("resume", other["id"])["tasks"][FIRST]["phase"], "ci")
        self.ci.write_text("success")
        self.assertEqual(self.invoke("resume", other["id"])["tasks"][FIRST]["phase"], "done")
        self.assertEqual(len(self.calls()), 4)

    def test_resume_rechecks_done_history_before_unlocking_a_dependency(self):
        third = f"{ISSUES}/03-check.md"
        self.ticket(FIRST)
        self.ticket(SECOND, "Blocked by: 01 AND 03")
        self.ticket(third)
        self.commit()
        self.remote()
        original = self.invoke("run", FIRST, "--publish")["tasks"][FIRST]
        other = self.invoke("run", third, "--publish")["tasks"][third]
        first_ci = self.directory / ("ci-" + original["merge_commit"])
        third_ci = self.directory / ("ci-" + other["merge_commit"])
        third_ci.write_text("pending")
        self.state = self.directory / "fresh"
        initial = self.invoke("run", ISSUES)
        self.assertEqual(initial["tasks"][FIRST]["phase"], "done")
        self.assertEqual(initial["tasks"][SECOND]["phase"], "waiting")
        first_ci.write_text("failure")
        third_ci.write_text("success")
        failed = self.invoke("resume")
        self.assertEqual(failed["tasks"][FIRST]["phase"], "reopened")
        self.assertTrue(failed["tasks"][FIRST]["release_pending"])
        self.assertEqual(failed["tasks"][SECOND]["phase"], "waiting")
        self.assertFalse(self.calls("02"))
        first_ci.write_text("success")
        self.assertEqual(self.invoke("resume")["tasks"][SECOND]["phase"], "approved")

    def test_whole_batch_follows_newer_delivery_without_extending_its_old_grant(self):
        third = f"{ISSUES}/03-dependency.md"
        self.ticket(FIRST)
        self.ticket(SECOND, "Blocked by: 01 AND 03")
        self.ticket(third, "Blocked by: 01")
        self.env["TASK_03"] = "pending-ci"
        self.commit()
        self.remote()
        batch = self.invoke("run", ISSUES, "--publish")
        original = batch["tasks"][FIRST]
        self.assertEqual(original["cleanup"], "absent")
        self.assertEqual(batch["tasks"][SECOND]["phase"], "waiting")
        self.git("worktree", "remove", original["worktree"])
        (self.directory / ("ci-" + batch["tasks"][third]["merge_commit"])).write_text("success")
        old_ci = self.directory / ("ci-" + original["merge_commit"])
        old_ci.write_text("failure")
        initial = self.state
        self.state = self.directory / "repair"
        self.invoke("run", FIRST, "--publish")
        repaired = self.invoke("retry")["tasks"][FIRST]
        self.assertEqual(repaired["phase"], "done", repaired.get("reason"))
        self.assertNotEqual(repaired["merge_commit"], original["merge_commit"])
        self.state = initial
        old_ci.write_text("success")
        new_ci = self.directory / ("ci-" + repaired["merge_commit"])
        new_ci.write_text("failure")
        failed = self.invoke("resume", batch["id"])["tasks"]
        self.assertFalse(self.calls("02"))
        self.assertEqual(failed[FIRST]["merge_commit"], repaired["merge_commit"])
        self.assertEqual(failed[FIRST]["head_commit"], repaired["head_commit"])
        self.assertFalse(failed[FIRST]["publish"])
        self.assertEqual(failed[FIRST]["phase"], "reopened")
        self.assertEqual(self.invoke("retry", batch["id"])["tasks"][SECOND]["phase"], "waiting")
        new_ci.write_text("success")
        self.assertEqual(self.invoke("resume", batch["id"])["tasks"][SECOND]["phase"], "done")

    def test_a_newer_failed_delivery_needs_a_fresh_grant_on_the_original_batch(self):
        self.ticket(FIRST)
        self.commit()
        self.remote()
        initial = self.state
        original = self.invoke("run", FIRST, "--publish")
        first = original["tasks"][FIRST]
        self.git("worktree", "remove", first["worktree"])
        (self.directory / ("ci-" + first["merge_commit"])).write_text("failure")
        self.state = self.directory / "repair"
        self.invoke("run", FIRST, "--publish")
        second = self.invoke("retry")["tasks"][FIRST]
        self.assertEqual(second["phase"], "done")
        self.git("worktree", "remove", second["worktree"])
        (self.directory / ("ci-" + second["merge_commit"])).write_text("failure")
        self.state = initial
        failed = self.invoke("resume")["tasks"][FIRST]
        self.assertEqual(failed["phase"], "reopened")
        self.assertFalse(failed["publish"])
        self.assertFalse(self.invoke("retry")["tasks"][FIRST]["publish"])
        granted = self.invoke("run", FIRST, "--publish")
        self.assertEqual(granted["id"], original["id"])
        self.assertTrue(granted["tasks"][FIRST]["publish"])
        self.assertFalse(Path(first["worktree"]).exists())
        fixed = self.invoke("retry")
        task = fixed["tasks"][FIRST]
        self.assertEqual(task["phase"], "done", task.get("reason"))
        self.assertEqual(task["reopened"][-1]["head_commit"], second["head_commit"])
        self.assertEqual(self.invoke("resume"), fixed)
        self.assertEqual(self.actions.read_text().splitlines(),
                         ["01 merge", "01 push"] + ["01 reopen", "01 merge", "01 push"] * 2)

    def test_done_refresh_tracks_ci_without_repeating_delivery_or_cleanup(self):
        self.ticket(FIRST)
        self.commit()
        self.remote()
        delivered = self.invoke("run", FIRST, "--publish")
        self.git("push", "origin", delivered["branch"])
        for conclusion, phase in (("pending", "ci"), ("failure", "reopened"), ("success", "done")):
            self.ci.write_text(conclusion)
            task = self.invoke("resume")["tasks"][FIRST]
            self.assertEqual(task["phase"], phase)
            self.assertEqual(task["release_pending"], phase != "done")
        self.assertEqual(len(self.calls()), 4)
        self.assertEqual(self.actions.read_text().splitlines(), ["01 merge", "01 push"])
        self.assertEqual(self.git("rev-parse", "origin/" + delivered["branch"]), delivered["head_commit"])
        with (self.root / FIRST).open("a", encoding="utf-8") as card:
            card.write("\n## Unreviewed change\n")
        self.commit()
        self.git("push", "origin", "master")
        for _ in range(2):
            unknown = self.invoke("resume")["tasks"][FIRST]
            self.assertEqual(unknown["phase"], "ci")
            self.assertTrue(unknown["release_pending"])
            self.assertFalse(unknown["publish"])
            self.assertIsNone(unknown["ci"])
        self.assertEqual(len(self.calls()), 4)

    def test_single_card_keeps_filtered_ci_fence_across_batches_and_query_errors(self):
        self.ticket(FIRST)
        self.ticket(SECOND)
        third = ".scratch/other/issues/03-build.md"
        self.ticket(third)
        self.commit()
        self.remote("pending")
        merged = self.invoke("run", FIRST, "--publish")["tasks"][FIRST]["merge_commit"]
        self.state = self.directory / "fresh"
        waiting = self.invoke("run", SECOND, "--publish")
        self.assertEqual(waiting["tasks"][SECOND]["phase"], "approved")
        self.assertEqual(list(waiting["tasks"]), [SECOND])
        self.assertEqual(waiting["mainline_pending"][FIRST]["merge_commit"], merged)
        self.ci.write_text("offline")
        other = self.invoke("run", third, "--publish")
        self.assertEqual(other["tasks"][third]["phase"], "approved")
        blocked = self.invoke("resume", waiting["id"])
        self.assertIn("待核实", blocked["mainline_pending"][FIRST]["reason"])
        summary = (self.state / waiting["id"] / "report.md").read_text("utf-8")
        self.assertIn(FIRST, summary)
        self.assertIn(merged, summary)
        self.assertIn("待核实", summary)
        self.assertEqual(self.actions.read_text().splitlines(), ["01 merge", "01 push"])
        self.ci.write_text("success")
        result = self.invoke("resume", waiting["id"])
        self.assertEqual(result["tasks"][SECOND]["phase"], "done")
        self.assertEqual(self.invoke("resume", waiting["id"]), result)
        self.assertEqual(self.actions.read_text().splitlines(), ["01 merge", "01 push", "02 merge", "02 push"])

    def supplement(self, path):
        with (self.root / path).open("a", encoding="utf-8") as card:
            card.write("\n## Implementation Report\n- Checks run: 补录离线验证结果\n")
        return self.commit()

    def test_fresh_publish_waits_for_the_last_verified_delivery_in_another_directory(self):
        version = "asset/docs/04-规格与任务/P8.9任务卡/02-test.md"
        self.ticket(FIRST)
        self.ticket(version, "Module: backup\nAction: verify-restore")
        self.ticket(SECOND)
        self.commit()
        self.remote("pending")
        for index, (previous, target) in enumerate(((FIRST, version), (version, SECOND))):
            with self.subTest(target=target):
                if index == 0:
                    delivered = self.invoke("run", previous, "--publish")
                merged = delivered["tasks"][previous]["merge_commit"]
                self.assertEqual(delivered["tasks"][previous]["phase"], "ci")
                if index == 0:
                    self.supplement(previous)
                unrelated = self.root / "notes"
                unrelated.write_text(str(index))
                current = self.commit()
                self.git("push", "origin", "master")
                (self.directory / ("ci-" + current)).write_text("offline")
                self.state = self.directory / f"fresh-{index}"
                plan = self.invoke("check", target, "--publish")
                self.assertFalse(self.state.exists())
                self.assertEqual(plan.get("mainline_pending", {}).get(previous, {}).get("merge_commit"), merged)
                self.assertEqual(plan["mainline_pending"][previous]["ci"]["state"], "pending")
                self.assertEqual(self.invoke("check", previous)["tasks"][previous]["merge_commit"], merged)
                waiting = self.invoke("run", target, "--publish")
                self.assertEqual(waiting["tasks"][target]["phase"], "approved")
                self.assertEqual(list(waiting["tasks"]), [target])
                (self.directory / ("ci-" + merged)).write_text("success")
                delivered = self.invoke("resume")
        self.assertEqual(self.actions.read_text().splitlines(),
                         ["01 merge", "01 push", "02 merge", "02 push", "02 merge", "02 push"])

    def test_tampered_approval_cannot_hide_behind_a_supplement_in_another_directory(self):
        other = ".scratch/other/issues/02-test.md"
        self.ticket(FIRST)
        self.ticket(other)
        self.commit()
        self.remote()
        self.invoke("run", FIRST, "--publish")
        card = self.root / FIRST
        card.write_bytes(card.read_bytes().replace(b"ready-for-agent", b"done"))
        self.commit()
        with card.open("a", encoding="utf-8") as report:
            report.write("\n## Implementation Report\n- Checks run: 补证\n")
        self.commit()
        self.git("push", "origin", "master")
        self.state = self.directory / "fresh"
        waiting = self.invoke("run", other, "--publish")
        for result in (waiting, self.invoke("resume")):
            self.assertEqual(result["tasks"][other]["phase"], "approved")
            self.assertIn("核实", result["mainline_pending"][FIRST]["reason"])
        self.assertEqual(self.actions.read_text().splitlines(), ["01 merge", "01 push"])

    def test_unavailable_history_is_not_a_free_publication_slot(self):
        self.ticket(FIRST)
        self.ticket(SECOND)
        self.commit()
        self.remote()
        self.invoke("run", FIRST, "--publish")
        self.state = self.directory / "offline"
        self.ci.write_text("offline")
        self.settings["technicalRetries"] = 0
        waiting = self.invoke("run", SECOND, "--publish")
        self.assertEqual(waiting["tasks"][SECOND]["phase"], "approved")
        self.assertEqual(self.invoke("resume")["tasks"][SECOND]["phase"], "approved")
        self.assertEqual(self.actions.read_text().splitlines(), ["01 merge", "01 push"])
        self.ci.write_text("success")
        done = self.invoke("resume")
        self.assertEqual(done["tasks"][SECOND]["phase"], "done")
        self.assertEqual(self.invoke("resume"), done)
        self.assertEqual(self.actions.read_text().splitlines(), ["01 merge", "01 push", "02 merge", "02 push"])

    def published_failure(self):
        self.ticket(FIRST)
        self.commit()
        self.remote("failure")
        original = self.invoke("run", FIRST, "--publish")["tasks"][FIRST]
        self.assertEqual(original["phase"], "reopened")
        self.git("worktree", "remove", original["worktree"])
        self.state = self.directory / "recovered"
        self.env["TASK_01"] = "repair"
        return original

    def test_retry_keeps_supplementary_reports_when_the_original_delivery_fails(self):
        self.ticket(FIRST)
        self.commit()
        self.remote("pending")
        original = self.invoke("run", FIRST, "--publish")["tasks"][FIRST]
        latest = self.supplement(FIRST)
        self.git("push", "origin", "master")
        (self.directory / ("ci-" + original["merge_commit"])).write_text("failure")
        self.assertEqual(self.invoke("resume")["tasks"][FIRST]["phase"], "reopened")
        self.env["TASK_01"] = "repair"
        result = self.invoke("retry")
        task = result["tasks"][FIRST]
        self.assertEqual(task["phase"], "done", task.get("error") or task.get("reason"))
        self.assertEqual(task["reopened"][0]["merge_commit"], original["merge_commit"])
        self.assertEqual(task["base"], latest)
        self.assertIn("补录离线验证结果", (self.root / FIRST).read_text("utf-8"))
        self.assertEqual(self.invoke("resume"), result)
        self.assertEqual(self.actions.read_text().splitlines().count("01 reopen"), 1)

    def test_historical_repair_accepts_a_verified_supplement_after_authorization(self):
        original = self.published_failure()
        self.invoke("run", FIRST, "--publish")
        latest = self.supplement(FIRST)
        self.git("push", "origin", "master")
        task = self.invoke("retry")["tasks"][FIRST]
        self.assertEqual(task["phase"], "done", task.get("error") or task.get("reason"))
        self.assertEqual(task["reopened"][0]["head_commit"], original["head_commit"])
        self.assertEqual(task["base"], latest)

    def test_retry_rebuilds_a_missing_worktree_on_the_verified_historical_branch(self):
        original = self.published_failure()
        failed = self.invoke("run", FIRST, "--publish")
        self.assertEqual(failed["tasks"][FIRST]["phase"], "reopened")
        self.assertFalse(Path(failed["worktree"]).exists())
        result = self.invoke("retry", failed["id"])
        task = result["tasks"][FIRST]
        self.assertEqual(task["phase"], "done", task.get("error") or task.get("reason"))
        self.assertEqual(task["branch"], original["branch"])
        self.assertEqual(task["base"], original["merge_commit"])
        self.assertEqual(task["reopened"][0]["head_commit"], original["head_commit"])
        self.assertNotEqual(task["merge_commit"], original["merge_commit"])
        self.assertEqual(self.invoke("resume"), result)
        self.assertEqual(self.actions.read_text().splitlines(),
                         ["01 merge", "01 push", "01 reopen", "01 merge", "01 push"])

    def test_missing_historical_branch_requires_explicit_publish_and_retry(self):
        original = self.published_failure()
        self.git("branch", "-d", original["branch"])
        readonly = self.invoke("run", FIRST)
        task = self.invoke("retry")["tasks"][FIRST]
        self.assertEqual(task["phase"], "reopened")
        self.assertIn("授权", task["reason"])
        self.assertFalse(Path(task["worktree"]).exists())
        self.assertEqual(self.git("branch", "--format=%(refname:short)"), "master")
        allowed = self.invoke("run", FIRST, "--publish")
        self.assertEqual(allowed["id"], readonly["id"])
        self.assertFalse(Path(task["worktree"]).exists())
        fixed = self.invoke("retry")["tasks"][FIRST]
        self.assertEqual(fixed["phase"], "done", fixed.get("error"))
        self.assertEqual(fixed["branch"], original["branch"])

    def test_historical_repair_retries_a_transient_reopen_in_its_own_tree(self):
        original = self.published_failure()
        self.settings.update(retryDelay=0, technicalRetries=1)
        (self.directory / "fail-reopen").touch()
        failed = self.invoke("run", FIRST, "--publish")
        fixed = self.invoke("retry", failed["id"])["tasks"][FIRST]
        self.assertEqual(fixed["phase"], "done", fixed.get("reason"))
        self.assertEqual(fixed["reopened"][0]["head_commit"], original["head_commit"])
        self.assertEqual(fixed["worktree"], failed["worktree"])
        self.assertEqual(self.actions.read_text().splitlines(),
                         ["01 merge", "01 push", "01 reopen", "01 reopen", "01 merge", "01 push"])

    def test_authorized_historical_repair_resumes_in_its_own_tree_after_budget_pause(self):
        original = self.published_failure()
        self.settings["budget"] = {"task_tokens": 0}
        failed = self.invoke("run", FIRST, "--publish")
        paused = self.invoke("retry")["tasks"][FIRST]
        self.assertEqual((paused["phase"], paused["checkpoint"]), ("budget", "repair"))
        self.assertEqual(self.git("-C", paused["worktree"], "rev-parse", "HEAD"), original["head_commit"])
        self.config.write_text('{"budget":{"task_tokens":100}}', encoding="utf-8")
        fixed = self.invoke("resume", failed["id"], "--config", self.config)["tasks"][FIRST]
        self.assertEqual(fixed["phase"], "done", fixed.get("reason"))
        self.assertEqual(fixed["worktree"], paused["worktree"])
        self.assertEqual(self.actions.read_text().splitlines().count("01 reopen"), 1)

    def test_a_paused_repair_must_not_start_on_a_pending_rerun(self):
        self.published_failure()
        self.settings["budget"] = {"task_tokens": 0}
        failed = self.invoke("run", FIRST, "--publish")
        self.assertEqual(self.invoke("retry")["tasks"][FIRST]["phase"], "budget")
        self.config.write_text('{"budget":{"task_tokens":100}}', encoding="utf-8")
        self.ci.write_text("pending")
        waiting = self.invoke("resume", failed["id"], "--config", self.config)
        self.assertEqual(waiting["tasks"][FIRST]["phase"], "ci")
        self.ci.write_text("success")
        self.assertEqual(self.invoke("resume")["tasks"][FIRST]["phase"], "done")
        self.assertNotIn("reopen", self.actions.read_text())

    def test_historical_repair_preserves_an_occupied_worktree_and_reports_why(self):
        original = self.published_failure()
        failed = self.invoke("run", FIRST, "--publish")
        occupied = Path(failed["worktree"])
        occupied.mkdir(parents=True)
        (occupied / "keep").write_text("untouched")
        task = self.invoke("retry")["tasks"][FIRST]
        self.assertIn("Claude", task["reason"])
        self.assertTrue(task["release_pending"])
        self.assertEqual((occupied / "keep").read_text(), "untouched")
        self.assertEqual(self.git("rev-parse", original["branch"]), original["head_commit"])
        self.assertEqual(len(self.calls()), 4)

    def test_history_with_pending_ci_is_tracked_without_new_publish_authority(self):
        self.ticket(FIRST)
        self.commit()
        self.remote("pending")
        original = self.invoke("run", FIRST, "--publish")["tasks"][FIRST]
        self.state = self.directory / "recovered"
        pending = self.invoke("run", FIRST)
        self.assertEqual(pending["tasks"][FIRST]["phase"], "ci")
        self.assertTrue(pending["tasks"][FIRST]["release_pending"])
        self.ci.write_text("success")
        task = self.invoke("resume")["tasks"][FIRST]
        self.assertEqual(task["phase"], "done")
        self.assertEqual(task["merge_commit"], original["merge_commit"])
        self.assertFalse(task["release_pending"])
        self.assertEqual(len(self.calls()), 4)

    def historical_failures(self, other=SECOND, *, first_depends_on_second=False):
        self.ticket(FIRST, "Blocked by: 02" if first_depends_on_second else "")
        self.ticket(other)
        self.ticket(f"{ISSUES}/03-independent.md")
        self.commit()
        self.remote()
        checks = []
        order = (other, FIRST) if first_depends_on_second else (FIRST, other)
        for path in order:
            delivered = self.invoke("run", path, "--publish")["tasks"][path]
            self.git("worktree", "remove", delivered["worktree"])
            checks.append(self.directory / ("ci-" + delivered["merge_commit"]))
        for check in checks:
            check.write_text("failure")
        self.state = self.directory / "repairs"
        return checks

    def test_confirmed_historical_failures_repair_serially_without_unknown_ci_or_unrelated_release(self):
        first, second = self.historical_failures()
        failed = self.invoke("run", ISSUES, "--publish")
        self.assertEqual([task["phase"] for task in failed["tasks"].values()], ["reopened", "reopened", "approved"])
        second.write_text("pending")
        waiting = self.invoke("retry")
        self.assertEqual(waiting["tasks"][FIRST]["phase"], "reopened")
        self.assertEqual(waiting["tasks"][SECOND]["phase"], "ci")
        self.assertNotIn("reopen", self.actions.read_text())
        second.write_text("failure")
        self.assertEqual(self.invoke("resume")["tasks"][SECOND]["phase"], "reopened")
        for _ in range(2):
            result = self.invoke("retry")
        self.assertEqual(result["progress"]["completed"], 2, result["tasks"][FIRST].get("reason"))
        self.assertEqual(self.actions.read_text().splitlines()[4:],
                         ["01 reopen", "01 merge", "01 push", "02 reopen", "02 merge", "02 push"])
        self.assertEqual(first.read_text(), "failure")
        self.assertEqual(self.invoke("resume")["progress"]["completed"], 3)

    def test_repairs_wait_for_a_failed_prerequisite_before_using_ticket_order(self):
        self.historical_failures(first_depends_on_second=True)
        self.invoke("run", ISSUES, "--publish")
        result = self.invoke("retry")
        self.assertEqual(self.actions.read_text().splitlines()[4:],
                         ["02 reopen", "02 merge", "02 push", "01 reopen", "01 merge", "01 push"])
        self.assertEqual(result["progress"]["completed"], 2)
        self.assertEqual(self.invoke("retry"), result)

    def test_a_queued_repair_rechecks_its_own_ci_after_the_previous_repair(self):
        _, second = self.historical_failures()
        second.unlink()
        self.ci.write_text("failure")
        self.env["TASK_01"] = "repair"
        failed = self.invoke("run", ISSUES, "--publish")["tasks"][SECOND]
        self.assertEqual(failed["phase"], "reopened")
        result = self.invoke("retry")["tasks"]
        self.assertEqual(result[FIRST]["phase"], "done")
        self.assertEqual(result[SECOND]["phase"], "done")
        self.assertEqual(result[SECOND]["merge_commit"], failed["merge_commit"])
        self.assertFalse(Path(failed["worktree"]).exists())
        self.assertEqual(self.actions.read_text().splitlines()[4:], ["01 reopen", "01 merge", "01 push"])

    def test_historical_repairs_in_independent_batches_keep_non_failures_behind_the_gate(self):
        version = "asset/docs/04-规格与任务/P8.9任务卡/02-test.md"
        first, second = self.historical_failures(version)
        first_batch = self.invoke("run", FIRST, "--publish")["id"]
        second_batch = self.invoke("run", version, "--publish")["id"]
        first.write_text("pending")
        self.assertEqual(self.invoke("retry", second_batch)["tasks"][version]["phase"], "reopened")
        first.write_text("failure")
        unrelated = self.invoke("run", f"{ISSUES}/03-independent.md", "--publish")["id"]
        second.write_text("offline")
        self.assertEqual(self.invoke("retry", first_batch)["tasks"][FIRST]["phase"], "reopened")
        self.assertNotIn("reopen", self.actions.read_text())
        second.write_text("failure")
        self.assertEqual(self.invoke("retry", first_batch)["tasks"][FIRST]["phase"], "done")
        self.assertEqual(self.invoke("resume", unrelated)["progress"]["completed"], 0)
        self.assertEqual(self.invoke("retry", second_batch)["tasks"][version]["phase"], "done")
        self.assertEqual(self.invoke("resume", unrelated)["progress"]["completed"], 1)
        self.assertEqual(self.actions.read_text().splitlines()[4:],
                         ["01 reopen", "01 merge", "01 push", "02 reopen", "02 merge", "02 push",
                          "03 integrate", "03 merge", "03 push"])

    def test_multiple_historical_ci_fences_allow_read_only_rechecks_on_resume(self):
        self.ticket(FIRST)
        self.ticket(SECOND)
        self.commit()
        self.remote()
        original = self.invoke("run", ISSUES, "--publish")
        self.assertEqual(original["progress"]["completed"], 2)
        published = self.actions.read_text()
        calls = [self.calls(), self.calls("02")]
        self.state = self.directory / "新机器"
        self.ci.write_text("pending")
        pending = self.invoke("run", ISSUES)
        for path in (FIRST, SECOND):
            self.assertEqual(pending["tasks"][path]["phase"], "ci")
            self.assertTrue(pending["tasks"][path]["release_pending"])
        self.ci.write_text("success")
        for _ in range(2):
            resumed = self.invoke("resume")
            for path in (FIRST, SECOND):
                task = resumed["tasks"][path]
                self.assertEqual(task["phase"], "done")
                self.assertFalse(task["release_pending"])
                self.assertEqual(task["merge_commit"], original["tasks"][path]["merge_commit"])
            self.assertEqual(resumed["usage"]["calls"], 0)
        self.assertEqual(self.actions.read_text(), published)
        self.assertEqual([self.calls(), self.calls("02")], calls)

    def test_retry_after_mainline_is_clean_does_not_repeat_an_approved_implementation(self):
        self.ticket(FIRST)
        self.commit()
        self.remote()
        approved = self.invoke("run", FIRST)
        dirt = self.root / "unrelated"
        dirt.write_text("preserve")
        blocked = self.invoke("run", FIRST, "--publish")
        self.assertFalse(self.actions.exists())
        self.assertIn("Dirty", blocked["tasks"][FIRST]["error"])
        self.assertEqual(dirt.read_text(), "preserve")
        dirt.unlink()
        released = self.invoke("retry")
        self.assertEqual(released["tasks"][FIRST]["phase"], "done")
        self.assertEqual(released["head_commit"], approved["head_commit"])
        self.assertEqual([item[0] for item in self.calls()], ["codex", "claude", "claude", "claude"])

    def test_default_state_and_repository_config_are_shared_without_bytecode_or_dirty_trees(self):
        self.ticket(FIRST)
        entry = self.root / "scripts" / "agent.py"
        entry.parent.mkdir()
        shutil.copyfile(ENTRY, entry)
        shutil.copytree(ENTRY.parent / "agent_loop", entry.parent / "agent_loop",
                        ignore=shutil.ignore_patterns("__pycache__"))
        self.commit()
        self.config.write_text(json.dumps(self.settings), encoding="utf-8")
        argv = [sys.executable, entry]
        subprocess.check_output([*argv, "check", FIRST, "--config", self.config], cwd=self.root, env=self.env)
        self.assertFalse((entry.parent / "agent_loop" / "__pycache__").exists())
        self.assertEqual(self.git("status", "--porcelain"), "")
        result = subprocess.run([*argv, "run", FIRST, "--config", self.config], cwd=self.root,
                                env=self.env, check=True, capture_output=True, timeout=30)
        report = json.loads(result.stdout)
        task_entry = Path(report["worktree"]) / "scripts" / "agent.py"
        status = subprocess.check_output([sys.executable, task_entry, "status"], env=self.env, cwd=report["worktree"])
        self.assertEqual(json.loads(status), report)
        self.assertEqual(self.git("-C", report["worktree"], "status", "--porcelain"), "")

    def test_missing_check_program_waits_then_resumes_at_the_pinned_check(self):
        executable = self.directory / ("check.cmd" if os.name == "nt" else "check")
        self.ticket(FIRST, checks=[["git", "diff", "--check"], [str(executable)]])
        self.settings["retryDelay"] = 0
        self.commit()
        waiting = self.invoke("run", FIRST)["tasks"][FIRST]
        self.assertEqual(waiting["phase"], "environment")
        self.assertIn("check", waiting["reason"])
        self.assertEqual(waiting["usage"]["calls"], 1)
        executable.write_text("@exit /b 0\n" if os.name == "nt" else "#!/bin/sh\nexit 0\n")
        executable.chmod(0o700)
        task = self.invoke("resume")["tasks"][FIRST]
        self.assertEqual(task["phase"], "approved")
        self.assertEqual(task["reviewed_commit"], waiting["candidate"])
        self.assertEqual([item["code"] for item in task["checks"]], [0, 127, 0])
        self.assertEqual(len(self.calls()), 2)

    def test_invalid_limits_and_command_overrides_return_json_without_starting_tasks(self):
        self.ticket(FIRST)
        self.commit()
        for key, value in (("commands", ["codex"]), ("budget", {"batch_usd": "bad"}),
                           ("timeouts", {"test": -1}), ("retryDelay", -1),
                           ("allowedModels", "demo"), ("models", {"review": "invalid"})):
            with self.subTest(key=key):
                original = self.settings
                self.settings = {**original, key: value}
                self.assertIn("error", self.invoke("check", FIRST, code=2))
                self.settings = original
        self.assertFalse(self.state.exists())
        self.assertFalse(self.calls())

    def test_release_budget_suspends_before_claiming_a_ci_fence(self):
        self.ticket(FIRST)
        self.commit()
        self.remote()
        self.settings["budget"] = {"task_usd": 0.2}
        task = self.invoke("run", FIRST, "--publish")["tasks"][FIRST]
        self.assertEqual(task["phase"], "budget")
        self.assertEqual(task["checkpoint"], "approved")
        self.assertFalse(task["release_pending"])
        self.assertFalse(task["owner"])
        self.assertFalse(self.actions.exists())
        self.assertEqual(self.invoke("retry")["usage"]["calls"], 2)
        self.assertIn("error", self.invoke("check", FIRST, "--pub", code=2))

    def test_lost_response_after_push_uses_observed_remote_and_never_repeats_it(self):
        self.ticket(FIRST)
        self.commit()
        self.remote("pending")
        self.env["TASK_01"] = "interrupt-push"
        pending = self.invoke("run", FIRST, "--publish")
        merged = pending["tasks"][FIRST]["merge_commit"]
        self.assertEqual(self.git("rev-parse", "origin/master"), merged)
        self.assertEqual(self.invoke("resume")["tasks"][FIRST]["phase"], "ci")
        self.ci.write_text("success")
        self.assertEqual(self.invoke("resume")["tasks"][FIRST]["phase"], "done")
        self.assertEqual(self.actions.read_text().splitlines(), ["01 merge", "01 push"])

    def test_explicit_budget_increase_resumes_only_the_original_review(self):
        self.ticket(FIRST)
        self.ticket(SECOND)
        self.commit()
        self.settings["budget"] = {"batch_tokens": 10, "task_usd": 1}
        stopped = self.invoke("run", FIRST)
        batch = stopped["id"]
        task = stopped["tasks"][FIRST]
        self.assertEqual((task["phase"], task["checkpoint"]), ("budget", "review"))
        other = self.invoke("run", SECOND)
        self.settings["budget"]["batch_tokens"] = 50
        self.assertEqual(self.invoke("run", FIRST)["id"], batch)
        for action in ("resume", "retry"):
            self.assertEqual(self.invoke(action, batch)["tasks"][FIRST]["phase"], "budget")
        self.config.write_text(json.dumps({
            "budget": {"batch_tokens": 50}, "commands": {"claude": ["unused"]},
            "models": {"review": {"model": "unapproved"}}, "allowedModels": ["unapproved"],
            "resources": ["gpu:1"], "publish": True,
        }), encoding="utf-8")
        resumed = self.invoke("resume", batch, "--config", self.config)
        self.assertEqual(resumed["id"], batch)
        expected = stopped["info"]["config"] | {"budget": self.settings["budget"]}
        self.assertEqual(resumed["info"]["config"], expected)
        self.assertFalse(resumed["tasks"][FIRST]["publish"])
        self.assertEqual(resumed["status"], "approved")
        self.assertEqual(resumed["reviewed_commit"], task["candidate"])
        self.assertEqual(resumed["tasks"][FIRST]["checks"], task["checks"])
        self.assertEqual(resumed["usage"]["roles"]["codex"], stopped["usage"]["roles"]["codex"])
        self.assertEqual(self.invoke("resume", batch)["usage"], resumed["usage"])
        self.assertEqual(self.invoke("status", other["id"]), other)
        self.assertEqual([call[0] for call in self.calls()], ["codex", "claude"])

    def test_raising_task_budget_resumes_cleanup_without_repeating_publication(self):
        self.ticket(FIRST)
        self.commit()
        self.remote("pending")
        paid = self.directory / "metered.py"
        paid.write_text(AGENT.replace('"result": "ok"', '"result": "ok", "total_cost_usd": 0.1'), encoding="utf-8")
        self.settings["commands"]["claude"][2] = str(paid)
        self.settings["budget"] = {"task_usd": 0.4}
        published = self.invoke("run", FIRST, "--publish")
        self.git("push", "origin", published["branch"])
        self.ci.write_text("success")
        waiting = self.invoke("resume")["tasks"][FIRST]
        self.assertEqual((waiting["phase"], waiting["cleanup"]), ("done", "budget"))
        self.assertFalse(waiting["release_pending"])
        self.assertEqual(self.invoke("retry")["usage"]["calls"], 4)
        self.config.write_text('{"budget":{"task_usd":0.5}}', encoding="utf-8")
        result = self.invoke("resume", published["id"], "--config", self.config)
        self.assertEqual(result["tasks"][FIRST]["cleanup"], "absent")
        self.assertEqual(result["tasks"][FIRST]["merge_commit"], waiting["merge_commit"])
        self.assertEqual(self.invoke("resume")["usage"]["calls"], 5)
        self.assertEqual(self.actions.read_text().splitlines(), ["01 merge", "01 push", "01 cleanup"])

    def test_budget_changes_require_valid_triggered_limits_and_explicit_batch(self):
        self.ticket(FIRST)
        internal = self.root / "budget.json"
        internal.write_text('{"budget":{"batch_tokens":50}}', encoding="utf-8")
        self.commit()
        limits = {"batch_tokens": 1, "task_tokens": 10, "task_usd": 1}
        self.settings["budget"] = limits
        paused = self.invoke("run", FIRST)
        batch = paused["id"]
        shutil.copyfile(internal, self.config)
        self.assertIn("error", self.invoke("resume", "--config", self.config, code=2))
        self.assertIn("error", self.invoke("resume", batch, "--config", internal, code=2))
        for budget in (None, {}, {"batch_tokens": 0}, {"batch_tokens": True}, {"batch_tokens": 1.5},
                       {"batch_tokens": float("inf")}, {"batch_tokens": float("nan")},
                       {"batch_tokens": "50"}, {"batch_tokens": 50, "task_usd": 2}, {"batch_usd": 2}):
            with self.subTest(budget=budget):
                self.config.write_text(json.dumps({"budget": budget}), encoding="utf-8")
                self.assertIn("error", self.invoke("resume", batch, "--config", self.config, code=2))
        self.assertEqual(self.invoke("status", batch)["info"], paused["info"])
        for update in ({"batch_tokens": 5}, {"batch_tokens": 50}):
            self.config.write_text(json.dumps({"budget": update}), encoding="utf-8")
            waiting = self.invoke("resume", batch, "--config", self.config)
            self.assertEqual(waiting["tasks"][FIRST]["phase"], "budget")
            self.assertEqual(waiting["usage"], paused["usage"])
        self.config.write_text('{"budget":{"task_tokens":20}}', encoding="utf-8")
        resumed = self.invoke("resume", batch, "--config", self.config)
        self.assertEqual(resumed["info"]["config"]["budget"], {"batch_tokens": 50, "task_tokens": 20, "task_usd": 1})
        self.assertEqual(resumed["status"], "approved")
        self.assertEqual(resumed["usage"]["calls"], 2)

    def test_preflight_requires_every_declared_resource_even_without_a_local_inventory(self):
        self.ticket(FIRST, 'Resources: ["gpu:1","model:h3"]')
        self.ticket(SECOND)
        self.commit()
        for available in (None, [], ["gpu:1"], ["gpu:1", "model:h3"]):
            with self.subTest(available=available):
                if available is not None:
                    self.settings["resources"] = available
                plan = self.invoke("check", ISSUES)
                if available == ["gpu:1", "model:h3"]:
                    self.assertEqual(plan["ready"], [FIRST, SECOND])
                else:
                    self.assertEqual(plan["ready"], [SECOND])
                    self.assertEqual(plan["tasks"][FIRST]["phase"], "environment")
                    self.assertIn("model:h3", plan["tasks"][FIRST]["reason"])
                    self.assertEqual("gpu:1" in plan["tasks"][FIRST]["reason"], not available)
        self.assertFalse(self.state.exists())
        self.assertFalse(self.calls() or self.calls("02"))
