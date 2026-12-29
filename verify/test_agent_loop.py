import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "agent-loop.ps1"


@unittest.skipUnless(os.name == "nt", "agent-loop.ps1 runs on Windows PowerShell")
class AgentLoopTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.run_command("git", "init")
        self.run_command("git", "checkout", "-b", "main")
        self.run_command("git", "config", "user.name", "Test User")
        self.run_command("git", "config", "user.email", "test@example.com")
        self.run_command("git", "config", "core.autocrlf", "false")

        (self.repo / "scripts").mkdir()
        if SCRIPT.exists():
            shutil.copy2(SCRIPT, self.repo / "scripts" / SCRIPT.name)
        (self.repo / "AGENTS.md").write_text("# Codex\n", "utf8")
        (self.repo / "CLAUDE.md").write_text("# Claude\n", "utf8")
        ticket = self.repo / ".scratch" / "demo" / "issues" / "01-add-widget.md"
        ticket.parent.mkdir(parents=True)
        ticket.write_text(
            "# Add widget\n\nStatus: ready-for-agent\n\n## Acceptance Criteria\n\n- Add widget.txt\n\n## Comments\n",
            "utf8",
        )
        self.run_command("git", "add", "-A")
        self.run_command("git", "commit", "-m", "seed agent loop test")
        self.base = self.run_command("git", "rev-parse", "HEAD").stdout.strip()

        self.bin = self.root / "bin"
        self.state = self.root / "state"
        self.bin.mkdir()
        self.state.mkdir()
        self.write_codex_stub()
        self.write_claude_stub()

    def run_command(self, *args, cwd=None, check=True):
        return subprocess.run(
            args,
            cwd=cwd or self.repo,
            check=check,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

    def write_codex_stub(self):
        (self.bin / "codex.ps1").write_text(
            r"""
$ErrorActionPreference = 'Stop'
$prompt = ($input | Out-String)
$state = $env:AGENT_TEST_STATE
$count_file = Join-Path $state 'codex-count.txt'
$count = 0
if (Test-Path -LiteralPath $count_file) { $count = [int](Get-Content -LiteralPath $count_file -Raw) }
$count++
[IO.File]::WriteAllText($count_file, "$count")
[IO.File]::WriteAllText((Join-Path $state "codex-prompt-$count.txt"), $prompt)
$cd_index = [Array]::IndexOf($args, '--cd')
if ($cd_index -lt 0) { throw 'missing --cd' }
$worktree = $args[$cd_index + 1]
Push-Location -LiteralPath $worktree
try {
    if ($count -eq 1) {
        [IO.File]::WriteAllText((Join-Path $worktree 'widget.txt'), "v1`n")
    } else {
        Add-Content -LiteralPath (Join-Path $worktree 'widget.txt') -Value "fix-$count"
    }
    Add-Content -LiteralPath (Join-Path $worktree '.scratch/demo/issues/01-add-widget.md') -Value "`nImplementation Report round $count"
    & git add widget.txt
    & git add .scratch/demo/issues/01-add-widget.md
    if ($LASTEXITCODE -ne 0) { throw 'git add failed' }
    & git commit -m "agent implementation $count" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'git commit failed' }
    if ($count -eq 2 -and $env:AGENT_TEST_REWRITE -eq '1') {
        & git reset --hard $env:AGENT_TEST_BASE | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'git reset failed' }
        [IO.File]::WriteAllText((Join-Path $worktree 'widget.txt'), "rewritten`n")
        Add-Content -LiteralPath (Join-Path $worktree '.scratch/demo/issues/01-add-widget.md') -Value "`nImplementation Report rewrite"
        & git add widget.txt
        & git add .scratch/demo/issues/01-add-widget.md
        & git commit -m "rewritten history" | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'git rewrite commit failed' }
    }
} finally {
    Pop-Location
}
Write-Output "codex round $count"
exit 0
""".lstrip(),
            "utf8",
        )

    def write_claude_stub(self):
        (self.bin / "claude.ps1").write_text(
            r"""
$ErrorActionPreference = 'Stop'
$prompt = ($input | Out-String)
$state = $env:AGENT_TEST_STATE
$count_file = Join-Path $state 'claude-count.txt'
$count = 0
if (Test-Path -LiteralPath $count_file) { $count = [int](Get-Content -LiteralPath $count_file -Raw) }
$count++
[IO.File]::WriteAllText($count_file, "$count")
[IO.File]::WriteAllText((Join-Path $state "claude-prompt-$count.txt"), $prompt)
$verdicts = ,'APPROVED'
if ($env:AGENT_TEST_VERDICTS) { $verdicts = $env:AGENT_TEST_VERDICTS -split ',' }
$verdict = $verdicts[[Math]::Min($count - 1, $verdicts.Length - 1)]
if ($verdict -eq 'CHANGES_REQUESTED') {
    Write-Output 'AGENT_LOOP_BLOCKING_BEGIN'
    Write-Output 'Blocking finding: widget.txt needs a review fix.'
    Write-Output 'AGENT_LOOP_BLOCKING_END'
    Write-Output 'Non-blocking suggestion: polish the wording.'
    Write-Output 'AGENT_LOOP_VERDICT: CHANGES_REQUESTED'
} elseif ($verdict -eq 'CONFLICT') {
    Write-Output 'AGENT_LOOP_VERDICT: CHANGES_REQUESTED'
    Write-Output 'AGENT_LOOP_VERDICT: APPROVED'
} elseif ($verdict -eq 'CHANGES_NO_BLOCK') {
    Write-Output 'AGENT_LOOP_VERDICT: CHANGES_REQUESTED'
} elseif ($verdict -eq 'APPROVED') {
    Write-Output 'AGENT_LOOP_VERDICT: APPROVED'
} else {
    Write-Output 'No structured verdict.'
}
exit 0
""".lstrip(),
            "utf8",
        )

    def run_loop(self, verdicts="APPROVED", extra_env=None):
        self.assertTrue(SCRIPT.exists(), "scripts/agent-loop.ps1 is missing")
        env = os.environ.copy()
        env["PATH"] = str(self.bin) + os.pathsep + env["PATH"]
        env["AGENT_TEST_STATE"] = str(self.state)
        env["AGENT_TEST_VERDICTS"] = verdicts
        env["AGENT_TEST_BASE"] = self.base
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(self.repo / "scripts" / SCRIPT.name),
                "-Ticket",
                ".scratch/demo/issues/01-add-widget.md",
                "-BaseRef",
                "main",
            ],
            cwd=self.repo,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )

    def test_codex_implements_branch_and_claude_approves(self):
        result = self.run_loop()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

        worktree = self.root / "repo-worktrees" / "codex-demo-01-add-widget"
        self.assertEqual(
            self.run_command("git", "branch", "--show-current", cwd=worktree).stdout.strip(),
            "codex/demo/01-add-widget",
        )
        self.assertEqual((worktree / "widget.txt").read_text("utf8").strip(), "v1")
        self.assertEqual(self.run_command("git", "rev-parse", "main").stdout.strip(), self.base)
        self.assertEqual((self.state / "codex-count.txt").read_text("utf8").strip(), "1")
        self.assertEqual((self.state / "claude-count.txt").read_text("utf8").strip(), "1")

        logs = self.root / "repo-worktrees" / "agent-logs" / "demo" / "01-add-widget"
        result_files = list(logs.glob("*/result.json"))
        self.assertEqual(len(result_files), 1)
        report = json.loads(result_files[0].read_text("utf-8-sig"))
        self.assertEqual(report["status"], "approved")
        self.assertEqual(report["rounds"], 1)

    def test_codex_fixes_changes_requested_until_claude_approves(self):
        result = self.run_loop("CHANGES_REQUESTED,APPROVED")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

        worktree = self.root / "repo-worktrees" / "codex-demo-01-add-widget"
        self.assertEqual(
            (worktree / "widget.txt").read_text("utf8").strip(),
            "v1\nfix-2",
        )
        self.assertEqual((self.state / "codex-count.txt").read_text("utf8").strip(), "2")
        self.assertEqual((self.state / "claude-count.txt").read_text("utf8").strip(), "2")
        rework_prompt = (self.state / "codex-prompt-2.txt").read_text("utf8")
        self.assertIn("widget.txt needs a review fix", rework_prompt)
        self.assertNotIn("Non-blocking suggestion", rework_prompt)
        self.assertEqual(
            len(self.run_command("git", "log", "--format=%H", f"{self.base}..HEAD", cwd=worktree).stdout.splitlines()),
            2,
        )

    def test_missing_verdict_fails_instead_of_approving(self):
        result = self.run_loop("NONE")
        self.assertNotEqual(result.returncode, 0)

        logs = self.root / "repo-worktrees" / "agent-logs" / "demo" / "01-add-widget"
        result_files = list(logs.glob("*/result.json"))
        self.assertEqual(len(result_files), 1)
        report = json.loads(result_files[0].read_text("utf-8-sig"))
        self.assertEqual(report["status"], "failed")
        self.assertIn("structured verdict", report["error"])
        self.assertEqual(self.run_command("git", "rev-parse", "main").stdout.strip(), self.base)

    def test_unready_ticket_is_rejected_before_creating_a_worktree(self):
        ticket = self.repo / ".scratch" / "demo" / "issues" / "01-add-widget.md"
        ticket.write_text(
            "# Add widget\n\nStatus: needs-triage\n\n## Acceptance Criteria\n\n- Add widget.txt\n",
            "utf8",
        )
        self.run_command("git", "add", ".scratch/demo/issues/01-add-widget.md")
        self.run_command("git", "commit", "-m", "mark ticket not ready")
        self.base = self.run_command("git", "rev-parse", "HEAD").stdout.strip()

        result = self.run_loop()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ready-for-agent", result.stderr)
        self.assertFalse((self.root / "repo-worktrees" / "codex-demo-01-add-widget").exists())

    def test_conflicting_verdicts_fail(self):
        result = self.run_loop("CONFLICT")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("multiple", result.stderr.lower())

    def test_changes_requested_requires_blocking_findings_block(self):
        result = self.run_loop("CHANGES_NO_BLOCK")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("blocking findings block", result.stderr.lower())

    def test_codex_cannot_rewrite_the_reviewed_history(self):
        result = self.run_loop(
            "CHANGES_REQUESTED,APPROVED",
            extra_env={"AGENT_TEST_REWRITE": "1"},
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("descendant", result.stderr.lower())
        self.assertEqual((self.state / "claude-count.txt").read_text("utf8").strip(), "1")


if __name__ == "__main__":
    unittest.main()
