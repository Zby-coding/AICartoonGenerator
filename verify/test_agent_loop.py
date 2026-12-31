import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "agent-loop.ps1"
EVIDENCE = (
    "- Minimality: reuse the widget file; no new dependency.\n"
    "- Documentation: read widget.txt and check that it contains v1.\n"
    "- Media: N/A - text files only."
)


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
[IO.File]::WriteAllText((Join-Path $state "codex-args-$count.txt"), ($args -join "`n"))
$cd_index = [Array]::IndexOf($args, '--cd')
if ($cd_index -lt 0) { throw 'missing --cd' }
$worktree = $args[$cd_index + 1]
$ticketRelative = $env:AGENT_TEST_TICKET
$ticket = Join-Path $worktree ($ticketRelative.Replace('/', '\'))
Push-Location -LiteralPath $worktree
try {
    if ($count -eq 1) {
        [IO.File]::WriteAllText((Join-Path $worktree 'widget.txt'), "v1`n")
    } else {
        Add-Content -LiteralPath (Join-Path $worktree 'widget.txt') -Value "fix-$count"
    }
    $ticketText = [IO.File]::ReadAllText($ticket, [Text.Encoding]::UTF8)
    if ($count -eq 1 -and $env:AGENT_TEST_MUTATE_TICKET -eq '1') {
        $ticketText = $ticketText.Replace('- Add widget.txt', '- Changed scope')
    }
    if ($ticketText -notmatch '(?m)^##\s+Comments\s*$') {
        $ticketText += "`n## Comments`n"
    }
    if ($env:AGENT_TEST_EMPTY_REPORT -eq '1') {
        $report = "`n## Implementation Report`n"
    } else {
        $branch = (& git branch --show-current).Trim()
        $report = @"

## Implementation Report — round $count

- Branch: $branch
- Commit: pending
- Changed files: widget.txt
- Commands run: agent-loop unittest
- Risks: none
$env:AGENT_TEST_EVIDENCE
"@
        if ($count -eq 2 -and $env:AGENT_TEST_INCOMPLETE_REWORK) {
            $report = $report.Replace($env:AGENT_TEST_EVIDENCE, '')
        }
        if ($env:AGENT_TEST_EVIDENCE_BEFORE_REPORT) {
            $report = $env:AGENT_TEST_EVIDENCE + "`n" + $report.Replace($env:AGENT_TEST_EVIDENCE, '')
        }
        if ($env:AGENT_TEST_CHECK_RECORD_REPORT -eq '1') {
            $report = $report.Replace(
                '- Commands run: agent-loop unittest',
                "### 检查记录`n`n- unittest: 15 passed"
            )
        }
    }
    $encoding = New-Object System.Text.UTF8Encoding([bool]$env:AGENT_TEST_BOM)
    if ($env:AGENT_TEST_BOM) { $ticketText = $ticketText -replace "\r?\n", "`r`n" }
    [IO.File]::WriteAllText($ticket, $ticketText + $report, $encoding)
    & git add widget.txt
    & git add -- $ticketRelative
    if ($LASTEXITCODE -ne 0) { throw 'git add failed' }
    & git commit -m "agent implementation $count" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'git commit failed' }
    if ($count -eq 2 -and $env:AGENT_TEST_REWRITE -eq '1') {
        & git reset --hard $env:AGENT_TEST_BASE | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'git reset failed' }
        [IO.File]::WriteAllText((Join-Path $worktree 'widget.txt'), "rewritten`n")
        $ticketText = [IO.File]::ReadAllText($ticket, [Text.Encoding]::UTF8)
        $report = @"

## Implementation Report — rewrite

- Branch: rewritten
- Commit: pending
- Changed files: widget.txt
- Commands run: rewrite
- Risks: history rewrite
"@
        [IO.File]::WriteAllText($ticket, $ticketText + $report, $encoding)
        & git add widget.txt
        & git add -- $ticketRelative
        & git commit -m "rewritten history" | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'git rewrite commit failed' }
    }
} finally {
    Pop-Location
}
Write-Output "codex round $count"
exit 0
""".lstrip(),
            "utf-8-sig",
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
} elseif ($verdict -eq 'APPROVED_WITH_BLOCK') {
    Write-Output 'AGENT_LOOP_BLOCKING_BEGIN'
    Write-Output 'Blocking finding: should prevent approval.'
    Write-Output 'AGENT_LOOP_BLOCKING_END'
    Write-Output 'AGENT_LOOP_VERDICT: APPROVED'
} elseif ($verdict -eq 'APPROVED_TRAILING') {
    Write-Output 'AGENT_LOOP_VERDICT: APPROVED'
    Write-Output 'trailing diagnostic text'
} elseif ($verdict -eq 'APPROVED') {
    Write-Output 'AGENT_LOOP_VERDICT: APPROVED'
} else {
    Write-Output 'No structured verdict.'
}
exit 0
""".lstrip(),
            "utf-8-sig",
        )

    def run_loop(self, verdicts="APPROVED", extra_env=None, ticket=".scratch/demo/issues/01-add-widget.md"):
        self.assertTrue(SCRIPT.exists(), "scripts/agent-loop.ps1 is missing")
        env = os.environ.copy()
        env["PATH"] = str(self.bin) + os.pathsep + env["PATH"]
        env["AGENT_TEST_STATE"] = str(self.state)
        env["AGENT_TEST_VERDICTS"] = verdicts
        env["AGENT_TEST_BASE"] = self.base
        env["AGENT_TEST_TICKET"] = ticket
        env["AGENT_TEST_EVIDENCE"] = EVIDENCE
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
                ticket,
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
        ticket_text = (worktree / ".scratch/demo/issues/01-add-widget.md").read_text("utf8")
        self.assertIn("Verdict: APPROVED", ticket_text)
        self.assertEqual(
            self.run_command("git", "status", "--porcelain", cwd=worktree).stdout.strip(),
            "",
        )

        logs = self.root / "repo-worktrees" / "agent-logs" / "demo" / "01-add-widget"
        result_files = list(logs.glob("*/result.json"))
        self.assertEqual(len(result_files), 1)
        report = json.loads(result_files[0].read_text("utf-8-sig"))
        self.assertEqual(report["status"], "approved")
        self.assertEqual(report["rounds"], 1)
        self.assertEqual(report["head_commit"], self.run_command("git", "rev-parse", "HEAD", cwd=worktree).stdout.strip())
        reviewed = self.run_command("git", "rev-parse", "HEAD^", cwd=worktree).stdout.strip()
        self.assertEqual(report["reviewed_commit"], reviewed)
        self.assertIn(reviewed, ticket_text)
        self.assertIn(reviewed, result.stdout)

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
        for number in (1, 2):
            for agent in ("codex", "claude"):
                prompt = (self.state / f"{agent}-prompt-{number}.txt").read_text("utf8").lower()
                for requirement in ("minimal diff", "documentation", "before/after", "quality", "sync"):
                    self.assertIn(requirement, prompt)
        first_review = self.run_command("git", "rev-parse", "HEAD~3", cwd=worktree).stdout.strip()
        self.assertIn(first_review, rework_prompt)
        self.assertEqual(
            len(self.run_command("git", "log", "--format=%H", f"{self.base}..HEAD", cwd=worktree).stdout.splitlines()),
            4,
        )
        ticket_text = (worktree / ".scratch/demo/issues/01-add-widget.md").read_text("utf8")
        self.assertIn("Verdict: CHANGES REQUESTED", ticket_text)
        self.assertIn("widget.txt needs a review fix", ticket_text)
        self.assertIn("Verdict: APPROVED", ticket_text)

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

    def test_codex_cannot_change_acceptance_criteria(self):
        result = self.run_loop(extra_env={"AGENT_TEST_MUTATE_TICKET": "1"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("rewrote", result.stderr.lower())
        self.assertFalse((self.state / "claude-count.txt").exists())

    def test_implementation_report_requires_evidence(self):
        result = self.run_loop(extra_env={"AGENT_TEST_EMPTY_REPORT": "1"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("required evidence", result.stderr.lower())
        self.assertFalse((self.state / "claude-count.txt").exists())

    def test_implementation_report_accepts_chinese_check_record(self):
        result = self.run_loop(extra_env={
            "AGENT_TEST_CHECK_RECORD_REPORT": "1",
            "AGENT_TEST_EVIDENCE": "- 最小实现：复用导出器\n- 文档：docs/export.md\n"
                                   "- 音视频：同机同素材同参数 6s → 4s，画面和音轨一致，音画偏差 0ms。",
        })
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        ticket_text = (
            self.root
            / "repo-worktrees"
            / "codex-demo-01-add-widget"
            / ".scratch/demo/issues/01-add-widget.md"
        ).read_text("utf8")
        self.assertIn("### 检查记录", ticket_text)

    def test_missing_empty_or_unexplained_evidence_blocks_review(self):
        source = self.repo / ".scratch/demo/issues/01-add-widget.md"
        for index, line in enumerate(EVIDENCE.splitlines()):
            field = line.split(":")[0]
            invalid = ["", field + ":   ", field + ": N/A", field + "：不适用。"]
            if field == "- Media":
                invalid.extend(["- Media: 不适用（N/A）", "- Media: N / A"])
            for case, replacement in enumerate(invalid):
                with self.subTest(field=field, replacement=replacement):
                    ticket = source.with_name(f"0{index + 2}-case-{case}.md")
                    shutil.copyfile(source, ticket)
                    relative = ticket.relative_to(self.repo).as_posix()
                    self.run_command("git", "add", relative)
                    self.run_command("git", "commit", "-m", "publish evidence test")
                    result = self.run_loop(ticket=relative, extra_env={
                        "AGENT_TEST_EVIDENCE": EVIDENCE.replace(line, replacement),
                    })
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(field[2:], result.stderr)
                    self.assertFalse((self.state / "claude-count.txt").exists())

    def test_rework_cannot_reuse_previous_evidence(self):
        result = self.run_loop("CHANGES_REQUESTED,APPROVED", {"AGENT_TEST_INCOMPLETE_REWORK": "1"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Minimality", result.stderr)
        self.assertEqual((self.state / "claude-count.txt").read_text("utf8"), "1")

    def test_evidence_before_the_report_does_not_count(self):
        result = self.run_loop(extra_env={"AGENT_TEST_EVIDENCE_BEFORE_REPORT": "1"})
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.state / "claude-count.txt").exists())

    def test_only_one_report_per_round(self):
        result = self.run_loop(extra_env={"AGENT_TEST_EVIDENCE": EVIDENCE + "\n## Implementation Report\n"})
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.state / "claude-count.txt").exists())

    def test_review_preserves_ticket_bytes(self):
        result = self.run_loop(extra_env={"AGENT_TEST_BOM": "1"})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        worktree = self.root / "repo-worktrees/codex-demo-01-add-widget"
        ticket = ".scratch/demo/issues/01-add-widget.md"
        reviewed = subprocess.check_output(["git", "show", f"HEAD^:{ticket}"], cwd=worktree)
        self.assertTrue(reviewed.startswith(b"\xef\xbb\xbf# Add widget\r\n"))
        self.assertTrue((worktree / ticket).read_bytes().startswith(reviewed))

    def assert_review_hook_rejected(self, change):
        hook = self.repo / ".git/hooks/pre-commit"
        hook.write_text(
            "#!/bin/sh\nif grep -q '^Verdict: APPROVED' \"$AGENT_TEST_TICKET\"; then\n"
            f"  {change}\nfi\n", "utf8", newline="\n"
        )
        result = self.run_loop()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("review record", result.stderr.lower())

    def test_review_commit_cannot_include_unreviewed_changes(self):
        self.assert_review_hook_rejected("echo extra >> widget.txt; git add widget.txt")

    def test_review_commit_cannot_change_ticket_mode(self):
        self.run_command("git", "config", "core.filemode", "false")
        self.assert_review_hook_rejected('git update-index --chmod=+x "$AGENT_TEST_TICKET"')

    def test_codex_uses_explicit_full_access_for_implementation_and_rework(self):
        result = self.run_loop("CHANGES_REQUESTED,APPROVED")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for round_number in (1, 2):
            args = (self.state / f"codex-args-{round_number}.txt").read_text("utf8")
            self.assertIn("--sandbox\ndanger-full-access", args)

    def test_stale_status_in_comments_is_ignored(self):
        ticket = self.repo / ".scratch" / "demo" / "issues" / "01-add-widget.md"
        ticket.write_text(
            "# Add widget\n\nStatus: needs-triage\n\n## Acceptance Criteria\n\n"
            "- Add widget.txt\n\n## Comments\n\nStatus: ready-for-agent\n",
            "utf8",
        )
        self.run_command("git", "add", ".scratch/demo/issues/01-add-widget.md")
        self.run_command("git", "commit", "-m", "put stale status in comments")
        self.base = self.run_command("git", "rev-parse", "HEAD").stdout.strip()

        result = self.run_loop()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ready-for-agent", result.stderr)
        self.assertFalse((self.root / "repo-worktrees" / "codex-demo-01-add-widget").exists())

    def test_blocked_ticket_waits_for_dependency_approval_on_base(self):
        blocked_relative = ".scratch/demo/issues/02-add-other.md"
        blocked = self.repo / blocked_relative
        blocked.write_text(
            "# Add other\n\n**Status:** ready-for-agent\n\n"
            "**Blocked by**　01\n\n## Acceptance Criteria\n\n- Add widget.txt\n",
            "utf8",
        )
        self.run_command("git", "add", blocked_relative)
        self.run_command("git", "commit", "-m", "publish blocked ticket")
        self.base = self.run_command("git", "rev-parse", "HEAD").stdout.strip()

        result = self.run_loop(ticket=blocked_relative)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("blocked by 01", result.stderr)
        self.assertFalse((self.root / "repo-worktrees" / "codex-demo-02-add-other").exists())

        dependency = self.repo / ".scratch" / "demo" / "issues" / "01-add-widget.md"
        dependency.write_text(
            dependency.read_text("utf8") + "\nVerdict: APPROVED\n",
            "utf8",
        )
        self.run_command("git", "add", ".scratch/demo/issues/01-add-widget.md")
        self.run_command("git", "commit", "-m", "approve dependency")
        self.base = self.run_command("git", "rev-parse", "HEAD").stdout.strip()

        result = self.run_loop(ticket=blocked_relative)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_published_ticket_path_and_bold_status_are_supported(self):
        relative = "asset/docs/04-规格与任务/P2.4任务卡/01-add-widget.md"
        ticket = self.repo / relative
        ticket.parent.mkdir(parents=True)
        ticket.write_text(
            "# Add widget\n\n**Status:** ready-for-agent\n\n"
            "## Acceptance Criteria\n\n- Add widget.txt\n",
            "utf8",
        )
        self.run_command("git", "add", relative)
        self.run_command("git", "commit", "-m", "publish P2.4 ticket")
        self.base = self.run_command("git", "rev-parse", "HEAD").stdout.strip()

        result = self.run_loop(ticket=relative)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        worktree = self.root / "repo-worktrees" / "codex-p24-01-add-widget"
        self.assertEqual(
            self.run_command("git", "branch", "--show-current", cwd=worktree).stdout.strip(),
            "codex/p24/01-add-widget",
        )

    def test_approval_with_blocking_findings_fails(self):
        result = self.run_loop("APPROVED_WITH_BLOCK")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("blocking findings", result.stderr.lower())

    def test_verdict_must_be_the_final_nonempty_line(self):
        result = self.run_loop("APPROVED_TRAILING")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("final nonempty line", result.stderr.lower())


if __name__ == "__main__":
    unittest.main()
