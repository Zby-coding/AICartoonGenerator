from dataclasses import replace
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.agent_loop import delivery
from scripts.agent_loop.delivery import git
from scripts.agent_loop.tickets import load_tickets


TICKET = ".scratch/demo/issues/01-add-voice.md"
BRANCH = "codex/demo/01-add-voice"
APPROVAL = {"verdict": "APPROVED", "blocking": "", "issues": []}


def workflow(commit, **changes):
    return {
        "name": "check", "path": ".github/workflows/check.yml", "workflow_id": 7,
        "event": "push", "head_branch": "master", "head_sha": commit,
        "id": 20, "run_attempt": 1, "status": "completed", "conclusion": "success",
        **changes,
    }


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "repo"
        self.worktree = Path(temp.name) / "task"
        self.root.mkdir()
        git(self.root, "init", "-q", "-b", "master")
        git(self.root, "config", "user.name", "Delivery Test")
        git(self.root, "config", "user.email", "test@example.com")
        git(self.root, "config", "core.hooksPath", ".git/hooks")
        git(self.root, "config", "core.autocrlf", "false")
        ticket = self.root / TICKET
        ticket.parent.mkdir(parents=True)
        ticket.write_bytes(b"\xef\xbb\xbfStatus: ready-for-agent\r\n\r\n## Comments\r\n")
        git(self.root, "add", "--", TICKET)
        self.base = self.commit(self.root)

    def commit(self, root):
        git(root, "commit", "-qm", f"Test change in {root.name}", "--allow-empty")
        return git(root, "rev-parse", "HEAD")

    def implement(self):
        delivery.prepare(self.root, self.worktree, BRANCH, self.base)
        with (self.worktree / TICKET).open("ab") as ticket:
            ticket.write(b"\r\n## Implementation Report\r\n")
        git(self.worktree, "add", "--", TICKET)
        return self.commit(self.worktree)

    def ticket(self, base):
        return load_tickets(self.root, base, TICKET)["01"]

    def merge(self, handoff):
        git(self.root, "merge", "-q", "--no-ff", "-m", "Deliver change", handoff)
        return git(self.root, "rev-parse", "HEAD")

    def release(self):
        remote = self.root.parent / "remote.git"
        git(self.root, "init", "-q", "--bare", str(remote))
        git(self.root, "remote", "add", "origin", str(remote))
        git(self.root, "push", "origin", "master")
        reviewed = self.implement()
        handoff = delivery.record_review(self.worktree, TICKET, reviewed, 1, APPROVAL)
        return delivery.Release(self.worktree, BRANCH, self.base, TICKET, reviewed, handoff)

    def publish(self):
        release = self.release()
        merged = self.merge(release.head_commit)
        git(self.root, "push", "origin", "master")
        return release, merged

    def test_new_worktree_starts_at_pinned_base_even_after_mainline_moves(self):
        self.commit(self.root)
        delivery.prepare(self.root, self.worktree, BRANCH, self.base)
        self.assertEqual(git(self.worktree, "rev-parse", "HEAD"), self.base)
        reviewed = self.commit(self.worktree)
        self.assertEqual(delivery.verify_worktree(self.worktree, BRANCH, self.base), reviewed)
        self.assertEqual(git(self.root, "branch", "--show-current"), "master")

    def test_prepare_refuses_existing_paths_branches_and_unpinned_input(self):
        with self.assertRaises(ValueError):
            delivery.prepare(self.root, self.worktree, "release", self.base)
        with self.assertRaises(ValueError):
            delivery.prepare(self.root, self.worktree, BRANCH, "master")
        self.worktree.mkdir()
        with self.assertRaises(FileExistsError):
            delivery.prepare(self.root, self.worktree, BRANCH, self.base)
        git(self.root, "branch", BRANCH, self.base)
        with self.assertRaises(subprocess.CalledProcessError):
            delivery.prepare(self.root, self.root.parent / "other", BRANCH, self.base)
        self.assertFalse((self.root.parent / "other").exists())

    def test_verify_requires_assigned_clean_root_and_ancestor(self):
        delivery.prepare(self.root, self.worktree, BRANCH, self.base)
        self.commit(self.worktree)
        other = self.commit(self.root)
        with self.assertRaises(subprocess.CalledProcessError):
            delivery.verify_worktree(self.worktree, BRANCH, other)
        with self.assertRaises(ValueError):
            delivery.verify_worktree(self.worktree, "codex/demo/02-mix", self.base)
        with self.assertRaises(ValueError):
            delivery.verify_worktree(self.worktree / ".scratch", BRANCH, self.base)
        (self.worktree / "new").touch()
        with self.assertRaises(ValueError):
            delivery.verify_worktree(self.worktree, BRANCH, self.base)
        git(self.worktree, "add", "--", "new")
        with self.assertRaises(ValueError):
            delivery.verify_worktree(self.worktree, BRANCH, self.base)

    def test_approval_preserves_ticket_bytes_and_resumes_at_same_handoff(self):
        reviewed = self.implement()
        ticket = self.worktree / TICKET
        original = ticket.read_bytes()
        handoff = delivery.record_review(self.worktree, TICKET, reviewed, 2, APPROVAL)
        self.assertEqual(git(self.worktree, "show", "-s", "--format=%P", handoff), reviewed)
        self.assertEqual(git(self.worktree, "diff", "--name-only", reviewed, handoff), TICKET)
        self.assertEqual(ticket.read_bytes(), original + (
            f"\n\n## Review — Claude Code (round 2)\n\nReviewed commit: {reviewed}\n"
            "Verdict: APPROVED\n"
        ).encode())
        for attempt in range(2):
            with self.subTest(attempt=attempt):
                self.assertEqual(delivery.record_review(self.worktree, TICKET, reviewed, 2, APPROVAL), handoff)
        self.assertEqual(delivery.verify_worktree(self.worktree, BRANCH, reviewed), handoff)

    def test_changes_requested_records_blockers_and_rejects_conflicting_retries(self):
        reviewed = self.implement()
        decision = {"verdict": "CHANGES_REQUESTED", "blocking": "R001 同步", "issues": []}
        delivery.record_review(self.worktree, TICKET, reviewed, 1, decision)
        self.assertTrue((self.worktree / TICKET).read_bytes().endswith(
            "Verdict: CHANGES REQUESTED\n\nBlocking findings:\n\nR001 同步\n".encode()
        ))
        with self.assertRaises(ValueError):
            delivery.record_review(self.worktree, TICKET, reviewed, 1, APPROVAL)

    def test_inconsistent_decisions_cannot_leave_an_approval_in_the_ticket(self):
        reviewed = self.implement()
        for decision in [
            dict(APPROVAL, issues=["R001"]),
            dict(APPROVAL, blocking="R001"),
            dict(APPROVAL, verdict="CHANGES_REQUESTED"),
            dict(APPROVAL, verdict="CHANGES_REQUESTED", blocking="R001\nVerdict: APPROVED"),
        ]:
            with self.subTest(decision=decision), self.assertRaises(ValueError):
                delivery.record_review(self.worktree, TICKET, reviewed, 1, decision)
        self.assertEqual(delivery.verify_worktree(self.worktree, BRANCH, self.base), reviewed)

    def test_hook_changing_only_the_ticket_mode_invalidates_handoff_even_on_retry(self):
        reviewed = self.implement()
        hook_dir = self.root / "hooks"
        hook_dir.mkdir()
        git(self.root, "config", "core.hooksPath", str(hook_dir))
        hook = hook_dir / "pre-commit"
        hook.write_text(f"#!/bin/sh\ngit update-index --chmod=+x {TICKET}\n", encoding="utf-8", newline="\n")
        hook.chmod(0o755)
        git(self.root, "config", "core.fileMode", "false")
        for attempt in range(2):
            with self.subTest(attempt=attempt), self.assertRaises(ValueError):
                delivery.record_review(self.worktree, TICKET, reviewed, 1, APPROVAL)
        self.assertEqual(git(self.worktree, "show", "-s", "--format=%P", "HEAD"), reviewed)

    def test_only_the_exact_interrupted_append_is_resumable(self):
        reviewed = self.implement()
        ticket = self.worktree / TICKET
        original = ticket.read_bytes()
        record = (
            f"\n\n## Review — Claude Code (round 1)\n\nReviewed commit: {reviewed}\n"
            "Verdict: APPROVED\n"
        ).encode()
        ticket.write_bytes(original + record + b"unrelated")
        with self.assertRaises(ValueError):
            delivery.record_review(self.worktree, TICKET, reviewed, 1, APPROVAL)
        self.assertEqual(ticket.read_bytes(), original + record + b"unrelated")
        ticket.write_bytes(original + record)
        handoff = delivery.record_review(self.worktree, TICKET, reviewed, 1, APPROVAL)
        self.assertEqual(git(self.worktree, "rev-parse", "HEAD^"), reviewed)
        self.assertEqual(ticket.read_bytes(), original + record)
        self.assertEqual(git(self.worktree, "rev-parse", "HEAD"), handoff)

    def test_review_requires_original_tracked_ticket_with_comments_before_writing(self):
        self.implement()
        wrong = self.worktree / "other.md"
        wrong.write_bytes(b"Status: ready-for-agent\n")
        git(self.worktree, "add", "--", "other.md")
        reviewed = self.commit(self.worktree)
        for path in ["missing.md", "other.md", "../outside.md", str(self.root / TICKET)]:
            with self.subTest(path=path), self.assertRaises(ValueError):
                delivery.record_review(self.worktree, path, reviewed, 1, APPROVAL)
        self.assertEqual(wrong.read_bytes(), b"Status: ready-for-agent\n")
        self.assertFalse((self.worktree.parent / "outside.md").exists())
        self.assertEqual(git(self.worktree, "rev-parse", "HEAD"), reviewed)

    def test_history_pins_first_parent_merge_even_after_later_mainline_commits(self):
        reviewed = self.implement()
        handoff = delivery.record_review(self.worktree, TICKET, reviewed, 1, APPROVAL)
        merged = self.merge(handoff)
        later = self.commit(self.root)
        self.assertEqual(delivery.historical(self.root, later, self.ticket(later)), {
            "state": "ci", "reviewed_commit": reviewed, "head_commit": handoff, "merge_commit": merged,
        })

    def test_supplementary_report_heading_must_start_on_its_own_line(self):
        _, merged = self.publish()
        with (self.root / TICKET).open("ab") as card:
            card.write(b"\n## Implementation Report\nfirst")
        git(self.root, "add", "--", TICKET)
        first = self.commit(self.root)
        self.assertEqual(delivery.current_delivery(self.root, first, TICKET)["merge_commit"], merged)
        with (self.root / TICKET).open("ab") as card:
            card.write(b"## Implementation Report\nsecond\n")
        git(self.root, "add", "--", TICKET)
        second = self.commit(self.root)
        self.assertEqual(delivery.current_delivery(self.root, second, TICKET)["state"], "manual")

    def test_ci_selects_latest_run_and_attempt_and_reopens_only_for_current_failure(self):
        _, merged = self.publish()
        old = workflow(merged)
        rerun = workflow(merged, run_attempt=2, status="in_progress")
        failed = workflow(merged, run_attempt=2, conclusion="failure")
        newer = workflow(merged, id=21)
        for runs, expected in [
            ([rerun, old], "pending"), ([old, rerun], "pending"),
            ([failed, old], "reopen"), ([newer, failed], "done"),
            ([workflow(merged, conclusion="skipped")], "pending"),
        ]:
            with self.subTest(runs=runs):
                result = delivery.ci_status(
                    self.root, "master", merged, [".github/workflows/check.yml"], runner=lambda *_: runs
                )
                self.assertEqual(result["state"], expected)
                self.assertEqual(result["merge_commit"], merged)
                if expected == "reopen":
                    self.assertEqual(result["checks"][".github/workflows/check.yml"], failed)

    def test_repair_waits_for_all_required_ci_conclusions(self):
        _, merged = self.publish()
        failed = workflow(merged, conclusion="failure")
        extra = workflow(merged, name="extra", workflow_id=8, id=21)
        for other in ([], [dict(extra, status="in_progress")], [dict(extra, conclusion="cancelled")], [extra]):
            with self.subTest(other=other):
                status = delivery.ci_status(self.root, "master", merged, ["check", "extra"],
                                            runner=lambda *_: [failed, *other])
                self.assertEqual(status["state"], "reopen" if other == [extra] else "pending")

    def test_ci_rejects_side_branch_sha_and_ambiguous_or_incomplete_run_evidence(self):
        release, merged = self.publish()
        with self.assertRaises(ValueError):
            delivery.ci_status(
                self.root, "master", release.head_commit, runner=lambda *_: [workflow(release.head_commit)]
            )
        for runs in [
            [workflow(merged), workflow(merged, workflow_id=10, id=25)],
            [workflow(merged), workflow(merged, conclusion="failure")],
            [workflow(merged, run_attempt=None)],
        ]:
            with self.subTest(runs=runs), self.assertRaises(ValueError):
                delivery.ci_status(self.root, "master", merged, runner=lambda *_: runs)

    def test_cleanup_requires_fresh_ci_and_exact_remote_task_before_proposing_a_lease(self):
        release, merged = self.publish()
        git(self.root, "push", "origin", BRANCH)
        ref = f"refs/heads/{BRANCH}"
        runs = [workflow(merged)]

        def cleanup():
            return delivery.cleanup_state(self.root, release, merged, authorized=True, runner=lambda *_: runs)

        self.assertEqual(delivery.cleanup_state(self.root, release, merged), {"state": "await_authorization"})
        runs.append(workflow(merged, run_attempt=2, status="queued", conclusion=None))
        self.assertEqual(cleanup()["state"], "pending")
        runs[1] = workflow(merged, run_attempt=2)
        ready = cleanup()
        self.assertEqual(ready["state"], "cleanup")
        self.assertIn(f"--force-with-lease={ref}:{release.head_commit} origin :{ref}", ready["prompt"])
        self.assertEqual(git(self.root, "ls-remote", "origin", ref), f"{release.head_commit}\t{ref}")
        git(self.root, "push", "origin", f"{merged}:{ref}")
        with self.assertRaises(ValueError):
            cleanup()
        git(self.root, "push", "origin", f":{ref}")
        for attempt in range(2):
            with self.subTest(attempt=attempt):
                self.assertEqual(cleanup(), {"state": "absent", "merge_commit": merged})

    def test_cleanup_rechecks_the_worktree_after_ci_returns(self):
        release, merged = self.publish()
        git(self.root, "push", "origin", BRANCH)

        def delayed_ci(root, main, commit):
            self.commit(self.worktree)
            return [workflow(commit)]

        with self.assertRaises(ValueError):
            delivery.cleanup_state(self.root, release, merged, authorized=True, runner=delayed_ci)

    def test_history_uses_direct_final_approval_after_reopening_an_older_merge(self):
        first = self.implement()
        self.merge(delivery.record_review(self.worktree, TICKET, first, 1, APPROVAL))
        with (self.root / TICKET).open("ab") as ticket:
            ticket.write(b"\n## Implementation Report\nCI repair\n")
        git(self.root, "add", "--", TICKET)
        reviewed = self.commit(self.root)
        with (self.root / TICKET).open("ab") as ticket:
            ticket.write((
                f"\n## Review — Claude Code (round 4)\n\nReviewed commit: {reviewed}\nVerdict: APPROVED\n"
            ).encode())
        git(self.root, "add", "--", TICKET)
        direct = self.commit(self.root)
        later = self.commit(self.root)
        self.assertEqual(delivery.historical(self.root, later, self.ticket(later)), {
            "state": "ci", "reviewed_commit": reviewed, "head_commit": direct, "merge_commit": direct,
        })

    def test_history_holds_stale_ticket_extra_changes_and_unproven_done_for_review(self):
        reviewed = self.implement()
        approved = delivery.record_review(self.worktree, TICKET, reviewed, 1, APPROVAL)
        merged = self.merge(approved)
        old = self.ticket(merged)
        with (self.root / TICKET).open("ab") as ticket:
            ticket.write(b"\n## Implementation Report\nCI repair\n")
        git(self.root, "add", "--", TICKET)
        repair = self.commit(self.root)
        with (self.root / TICKET).open("ab") as ticket:
            ticket.write((
                f"\n## Review — Claude Code (round 2)\nReviewed commit: {repair}\nVerdict: APPROVED\n"
            ).encode())
        (self.root / "extra").touch()
        git(self.root, "add", "--", "extra", TICKET)
        mixed = self.commit(self.root)
        (self.root / TICKET).write_bytes(b"Status: done\n## Comments\n## Review\nVerdict: APPROVED\n")
        git(self.root, "add", "--", TICKET)
        missing = self.commit(self.root)
        for base, ticket in [(repair, old), (repair, self.ticket(repair)), (mixed, self.ticket(mixed)),
                             (missing, self.ticket(missing)), (merged, self.ticket(missing))]:
            with self.subTest(base=base):
                self.assertEqual(delivery.historical(self.root, base, ticket)["state"], "manual")
        initial = delivery.historical(self.root, self.base, self.ticket(self.base))
        self.assertEqual(initial["state"], "unreviewed")

    def test_legacy_review_without_round_can_bind_a_chinese_sha_to_its_parent(self):
        with (self.root / TICKET).open("ab") as ticket:
            ticket.write((
                f"\n## Claude Review\n审核 SHA `{self.base}`\n"
                "## Standards\n通过\n## Spec\n通过\nVerdict: APPROVED\n"
            ).encode())
        git(self.root, "add", "--", TICKET)
        direct = self.commit(self.root)
        result = delivery.historical(self.root, direct, self.ticket(direct))
        self.assertEqual(result["state"], "ci")
        self.assertEqual(result["reviewed_commit"], self.base)

    def test_release_waits_for_handoff_and_authorization_before_suggesting_exact_merge(self):
        release = self.release()
        pending = delivery.release_state(self.root, replace(release, head_commit=""))
        self.assertEqual(pending, {"state": "handoff"})
        self.assertEqual(delivery.release_state(self.root, release), {"state": "await_authorization"})
        ready = delivery.release_state(self.root, release, authorized=True)
        self.assertEqual(ready["state"], "merge")
        for expected in (release.head_commit, release.reviewed_commit, self.base, "master", "--no-ff"):
            self.assertIn(expected, ready["prompt"])
        self.assertEqual(git(self.root, "rev-parse", "master"), self.base)

    def test_resume_finds_exact_merge_then_live_push_without_repeating_either(self):
        release = self.release()
        merged = self.merge(release.head_commit)
        for attempt in range(2):
            with self.subTest(before_push=attempt):
                state = delivery.release_state(self.root, release, authorized=True)
                self.assertEqual((state["state"], state["merge_commit"]), ("push", merged))
                self.assertIn(f"{merged}:refs/heads/master", state["prompt"])
        git(self.root, "push", "origin", "master")
        git(self.root, "update-ref", "refs/remotes/origin/master", self.base)
        for attempt in range(2):
            with self.subTest(after_push=attempt):
                self.assertEqual(delivery.release_state(self.root, release, authorized=True),
                                 {"state": "ci", "merge_commit": merged})
        self.commit(self.root)
        git(self.root, "push", "origin", "master")
        self.assertEqual(delivery.release_state(self.root, release, authorized=True)["merge_commit"], merged)
        with self.assertRaises(ValueError):
            delivery.release_state(self.root, release, authorized=True, merge_commit=self.base)

    def test_unreviewed_merge_tree_stops_publication_even_with_the_right_parents(self):
        release = self.release()
        git(self.root, "merge", "--no-ff", "--no-commit", release.head_commit)
        (self.root / "extra").touch()
        git(self.root, "add", "--", "extra")
        merged = self.commit(self.root)
        with self.assertRaises(ValueError):
            delivery.release_state(self.root, release, authorized=True)
        self.assertEqual(delivery.historical(self.root, merged, self.ticket(merged))["state"], "manual")

    def test_advancing_mainline_requires_integration_then_fresh_checks_and_approval(self):
        release = self.release()
        latest = self.commit(self.root)
        git(self.root, "push", "origin", "master")
        integrate = delivery.release_state(self.root, release, authorized=True)
        self.assertEqual(integrate["state"], "integrate")
        self.assertEqual(integrate["base"], latest)
        self.assertIn(latest, integrate["prompt"])
        git(self.worktree, "merge", "--no-ff", "-m", "Integrate master", latest)
        integrated = git(self.worktree, "rev-parse", "HEAD")
        self.assertEqual(delivery.release_state(self.root, release, authorized=True), {
            "state": "recheck", "base": latest, "head_commit": integrated,
        })
        with self.assertRaises(ValueError):
            unreviewed = replace(release, base=latest, head_commit=integrated)
            delivery.release_state(self.root, unreviewed, authorized=True)
        fresh = delivery.record_review(self.worktree, TICKET, integrated, 2, APPROVAL)
        renewed = replace(release, base=latest, reviewed_commit=integrated, head_commit=fresh)
        self.assertEqual(delivery.release_state(self.root, renewed, authorized=True)["state"], "merge")

    def test_matching_names_and_objects_in_an_unassigned_clone_cannot_authorize_release(self):
        release = self.release()
        clone = self.root.parent / "clone"
        git(self.root, "clone", "-q", "-b", BRANCH, str(self.root), str(clone))
        with self.assertRaises(ValueError):
            delivery.release_state(self.root, replace(release, worktree=clone), authorized=True)
        with self.assertRaises(ValueError):
            delivery.release_state(self.root, replace(release, main="other"), authorized=True)
        self.commit(self.worktree)
        with self.assertRaises(ValueError):
            delivery.release_state(self.root, release, authorized=True)

    def test_remote_git_and_gh_are_bounded_noninteractive_and_retain_diagnostics(self):
        _, merged = self.publish()
        run_command = subprocess.check_output
        observed = set()

        def launch(argv, **options):
            if argv[:2] in (["git", "ls-remote"], ["gh", "api"]):
                observed.add(argv[0])
                self.assertGreater(options["timeout"], 0)
                self.assertEqual(options["stdin"], subprocess.DEVNULL)
                self.assertEqual(options["stderr"], subprocess.PIPE)
                self.assertEqual(options["env"]["GIT_TERMINAL_PROMPT"], "0")
                self.assertEqual(options["env"]["GH_PROMPT_DISABLED"], "1")
            if argv[0] == "gh":
                raise subprocess.TimeoutExpired(argv, options["timeout"], stderr=b"CI unavailable")
            return run_command(argv, **options)

        with patch("subprocess.check_output", side_effect=launch):
            with self.assertRaises(subprocess.TimeoutExpired) as failure:
                delivery.ci_status(self.root, "master", merged)
        self.assertEqual(observed, {"git", "gh"})
        self.assertEqual(failure.exception.stderr, b"CI unavailable")
        self.assertIn(f"head_sha={merged}", failure.exception.cmd)

    def test_ci_needs_all_required_push_workflows_on_the_exact_remote_mainline_commit(self):
        release, merged = self.publish()
        later = self.commit(self.root)
        git(self.root, "push", "origin", "master")
        runs = [
            workflow(later), workflow(release.head_commit), workflow(merged, head_branch=BRANCH),
            workflow(merged, event="pull_request"), workflow(merged, name="unrelated"),
        ]

        def runner(root, main, commit):
            self.assertEqual((root, main, commit), (self.root, "master", merged))
            return runs

        def state():
            return delivery.ci_status(self.root, "master", merged, ["check", "docs"], runner=runner)["state"]

        self.assertEqual(state(), "pending")
        runs.append(workflow(merged))
        self.assertEqual(state(), "pending")
        runs.append(workflow(merged, name="docs", path=".github/workflows/docs.yml", workflow_id=8, id=21))
        self.assertEqual(state(), "done")
        with self.assertRaises(ValueError):
            delivery.ci_status(self.root, "master", merged, [], runner=runner)
        with self.assertRaises(ValueError):
            delivery.ci_status(self.root, "master", self.commit(self.root), runner=runner)

    def test_chinese_two_axis_review_with_bullets_is_historical_evidence_only(self):
        reviewed = self.implement()
        with (self.worktree / TICKET).open("ab") as ticket:
            ticket.write((
                f"\n## Claude Review\n\n审核 SHA `{reviewed}`\n\n"
                "## Standards\n\n**通过，0 项阻塞。**\n\n- 复用了主线实现。\n- 文档及报告已提交。\n\n"
                "## Spec\n\n**通过，0 项阻塞。**\n\n- 主线配音状态保留。\n- 同步偏移 0 ms。\n\n"
                "Verdict: APPROVED\n"
            ).encode())
        git(self.worktree, "add", "--", TICKET)
        handoff = self.commit(self.worktree)
        release = delivery.Release(self.worktree, BRANCH, self.base, TICKET, reviewed, handoff)
        with self.assertRaises(ValueError):
            delivery.release_state(self.root, release, authorized=True)
        with self.assertRaises(ValueError):
            delivery.record_review(self.worktree, TICKET, reviewed, 1, APPROVAL)
        merged = self.merge(handoff)
        self.assertEqual(delivery.historical(self.root, merged, self.ticket(merged)), {
            "state": "ci", "reviewed_commit": reviewed, "head_commit": handoff, "merge_commit": merged,
        })
