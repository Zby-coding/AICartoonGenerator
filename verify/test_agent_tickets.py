from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from textwrap import dedent
import unittest

from scripts.agent_loop.tickets import load_tickets, ordered


ISSUES = ".scratch/demo/issues"


class TicketTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.git("init", "-q")
        self.git("config", "user.name", "Ticket Test")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "core.autocrlf", "false")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, encoding="utf-8").strip()

    def write(self, path, content):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, encoding="utf-8", newline="\n")

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "Publish tickets")
        return self.git("rev-parse", "HEAD")

    def publish(self, *headers):
        for number, header in enumerate(headers, 1):
            self.write(f"{ISSUES}/{number:02}-demo.md", f"Status: ready-for-agent\n{header}")
        return load_tickets(self.root, self.commit(), ISSUES)

    def test_execution_fields_are_data_from_the_header(self):
        self.write(f"{ISSUES}/01-backup.md", dedent("""\
        # 创建备份
        **Status**: ready-for-agent
        Module: project
        Action: create-backup
        Priority: 5
        Platform: macos
        Model: local
        Effort: high
        Files: ["backup.py","项目 1.md"]
        Resources: ["gpu","browser"]
        Checks: [["python","-B","check one.py"],["git","diff","--check"]]
        **定稿依据**　已确认
        ## Comments
        Priority: 100
        Checks: [["other"]]
        """))
        self.write(f"{ISSUES}/02-list.md", "**Status:** ready-for-human\nModule: project")
        tickets = load_tickets(self.root, self.commit(), ISSUES)
        first = tickets["01"]
        self.assertEqual(first.status, "ready-for-agent")
        self.assertEqual(first.branch, "codex/project/01-create-backup")
        self.assertEqual(first.priority, 5)
        self.assertEqual(first.files, ["backup.py", "项目 1.md"])
        self.assertEqual(first.resources, ["gpu", "browser"])
        self.assertEqual(first.checks, [["python", "-B", "check one.py"], ["git", "diff", "--check"]])
        self.assertEqual((first.platform, first.model, first.effort), ("macos", "local", "high"))
        self.assertFalse(first.error)
        second = tickets["02"]
        self.assertEqual(second.status, "ready-for-human")
        self.assertEqual(second.branch, "codex/project/02-list")
        self.assertEqual(second.priority, 0)
        self.assertFalse(second.checks)

    def test_reads_one_directory_at_the_fixed_commit(self):
        path = f"{ISSUES}/01-add-voice.md"
        content = "# Add voice\nStatus: ready-for-agent\n\n## Notes\nStatus: done\n"
        self.write(path, content)
        self.write(f"{ISSUES}/02-verify.md", "Status: needs-info\nBlocked by: 01\n")
        self.write(f"{ISSUES}/README.md", "Notes")
        self.write(".scratch/demo/spec.md", "# Demo")
        self.write(".scratch/other/issues/01-other.md", "Status: done")
        base = self.commit()
        self.write(path, "Status: done")
        self.commit()
        self.write(path, "Status: wontfix")
        before = self.git("status", "--porcelain")

        for target in (path, ISSUES, ".scratch/demo", ".scratch/demo/spec.md"):
            with self.subTest(target=target):
                tickets = load_tickets(self.root, base, target)
                self.assertEqual(set(tickets), {"01", "02"})
                first = tickets["01"]
                self.assertEqual(first.path, path)
                self.assertEqual(first.number, "01")
                self.assertEqual(first.title, "Add voice")
                self.assertEqual(first.content, content)
                self.assertEqual(first.status, "ready-for-agent")
                self.assertEqual(first.branch, "codex/demo/01-add-voice")
                self.assertEqual(tickets["02"].status, "needs-info")

        self.assertEqual(self.git("status", "--porcelain"), before)
        self.assertEqual((self.root / path).read_text(encoding="utf-8"), "Status: wontfix")

    def test_release_history_is_independent_of_status(self):
        folder = "asset/docs/04-规格与任务/P2.4任务卡"
        spec = "asset/docs/04-规格与任务/P2.4-SPEC.md"
        self.write(spec, "# P2.4")
        self.write(f"{folder}/01-backup-format.md", (
            "**Status:** done\n## Comments\n## Review — Claude Code\nVerdict: APPROVED\n"
        ))
        self.write(f"{folder}/04-cli-and-docs.md", (
            "**Status:** ready-for-agent\n## Comments\n## Review — Claude Code (round 2)\n"
            "Reviewed commit: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\nVerdict: APPROVED\n"
            "## Implementation Report\nStatus: done\n## Review — Claude Code (round 3)\n"
            "Reviewed commit: bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb\nVerdict: CHANGES REQUESTED\n"
        ))
        base = self.commit()
        for target in (folder, spec, f"{folder}/04-cli-and-docs.md"):
            with self.subTest(target=target):
                tickets = load_tickets(self.root, base, target)
                self.assertEqual(tickets["01"].status, "done")
                self.assertEqual(tickets["01"].verdict, "APPROVED")
                self.assertFalse(tickets["01"].reviewed_commit)
                latest = tickets["04"]
                self.assertEqual(latest.branch, "codex/p24/04-cli-and-docs")
                self.assertEqual(latest.status, "ready-for-agent")
                self.assertEqual(latest.verdict, "CHANGES_REQUESTED")
                self.assertEqual(latest.reviewed_commit, "b" * 40)

    def test_legacy_review_sha_belongs_only_to_its_own_verdict(self):
        header = "Status: ready-for-agent\n## Example\nVerdict: APPROVED\n## Comments\n"
        report = "## Implementation Report\nVerdict: APPROVED\n"
        review = (
            "## Claude Review\n审核 SHA `62713f9a5d6fe7414c87df042887ef1d5ad76388`\n"
            "## Standards\n通过\n## Spec\n通过\nVerdict: APPROVED\n"
        )
        self.write(f"{ISSUES}/01-voice.md", header + report + review)
        self.write(f"{ISSUES}/02-demo.md", header + report)
        self.write(f"{ISSUES}/03-rework.md", header + review + "## Review\nVerdict: CHANGES_REQUESTED")
        tickets = load_tickets(self.root, self.commit(), ISSUES)
        self.assertEqual(tickets["01"].verdict, "APPROVED")
        self.assertEqual(tickets["01"].reviewed_commit, "62713f9a5d6fe7414c87df042887ef1d5ad76388")
        self.assertFalse(tickets["02"].verdict)
        self.assertEqual(tickets["03"].verdict, "CHANGES_REQUESTED")
        self.assertFalse(tickets["03"].reviewed_commit)

    def test_p24_03_uses_the_confirmed_ticket_dependencies(self):
        folder = "asset/docs/04-规格与任务/P2.4任务卡"
        spec = "asset/docs/04-规格与任务/P2.4-SPEC.md"
        self.write(spec, "| 03 | 01 |\n")
        for number, blocked in (("01", "无（可立即开始）"), ("02", "01"), ("03", "01、02")):
            self.write(f"{folder}/{number}-restore.md", (
                f"**Blocked by**　{blocked}\n**Status:** ready-for-agent\n## Comments\nVerdict: APPROVED\n"
            ))
        tickets = load_tickets(self.root, self.commit(), spec)
        self.assertTrue(tickets["01"].satisfied(set()))
        self.assertFalse(tickets["02"].satisfied(set()))
        self.assertFalse(tickets["03"].satisfied({"01"}))
        self.assertTrue(tickets["03"].satisfied({"01", "02"}))

    def test_p22_15_and_parenthesized_conditions_agree(self):
        for number, blocked in (("07", "无"), ("10", "None"), ("11", "无（可立即开始）")):
            self.write(f"{ISSUES}/{number}-base.md", f"Status: done\nBlocked by: {blocked}")
        self.write(f"{ISSUES}/15-timeline-cut.md", (
            "**Status:** done\n**Blocked by**　07，且 10 或 11 至少完成一项"
        ))
        self.write(f"{ISSUES}/16-cut.md", "Status: ready-for-agent\n**Blocked by:** 07 AND (10 OR 11)")
        tickets = load_tickets(self.root, self.commit(), ISSUES)
        for number in ("07", "10", "11"):
            self.assertTrue(tickets[number].satisfied(set()))
        for number in ("15", "16"):
            with self.subTest(number=number):
                ticket = tickets[number]
                self.assertTrue(ticket.satisfied({"07", "10"}))
                self.assertTrue(ticket.satisfied({"07", "11"}))
                self.assertFalse(ticket.satisfied({"07"}))
                self.assertFalse(ticket.satisfied({"10", "11"}))

    def test_ranges_and_lists_bind_before_or(self):
        tickets = self.publish(
            "", "", "", "",
            "Blocked by: 01..03 OR 04",
            "**Blocked by**: 01 OR 02 AND 03",
            "Blocked by: 01, 02，03、　04",
        )
        self.assertTrue(tickets["05"].satisfied({"01", "02", "03"}))
        self.assertFalse(tickets["05"].satisfied({"01", "03"}))
        self.assertTrue(tickets["05"].satisfied({"04"}))
        self.assertTrue(tickets["06"].satisfied({"01"}))
        self.assertFalse(tickets["06"].satisfied({"02"}))
        self.assertTrue(tickets["06"].satisfied({"02", "03"}))
        self.assertFalse(tickets["07"].satisfied({"01", "02", "03"}))
        self.assertTrue(tickets["07"].satisfied({"01", "02", "03", "04"}))

    def test_bad_headers_are_reported_per_ticket_with_the_source(self):
        invalid = (
            "Status : done", "Blocked by: 01\nBlocked by ：02",
            "Status: done", "**Blocked by:** 01\nBlocked by: 02",
            "Blocked by: 02..01", "Blocked by: 01 AND (02 OR)", "Blocked by: 01 maybe 02",
            "Priority: urgent", 'Files: {"a":1}', 'Resources: [false]',
            'Checks: ["git diff"]', "Checks: [[]]", 'Checks: [["git",1]]', "Checks: [",
            "Module: ../other", "Action: bad name", "Platform: one\nPlatform: two",
        )
        self.write(f"{ISSUES}/90-missing.md", "# No status\n## Comments\nStatus: ready-for-agent")
        tickets = self.publish("Extra: one\nExtra: two", *invalid)
        self.assertTrue(tickets["01"].satisfied(set()))
        self.assertIn("Status", tickets["90"].error)
        for number, header in enumerate(invalid, 2):
            with self.subTest(header=header):
                ticket = tickets[f"{number:02}"]
                self.assertIn(ticket.path, ticket.error)
                self.assertIn(header.splitlines()[-1], ticket.error)
                self.assertFalse(ticket.satisfied(set(tickets)))

    def test_bad_references_and_overlapping_cycles_are_local(self):
        self.write(f"{ISSUES}/01-other.md", "Status: ready-for-agent")
        tickets = self.publish(
            "", "Blocked by: 01", "Blocked by: 09 AND 20",
            "Blocked by: 05", "Blocked by: 04 OR 06", "Blocked by: 05",
            "Blocked by: 07", "Blocked by: 04 OR 09", "",
        )
        self.assertIn("01-demo.md", tickets["01"].error)
        self.assertIn("01-other.md", tickets["01"].error)
        self.assertIn("Blocked by: 01", tickets["02"].error)
        self.assertIn("09 AND 20", tickets["03"].error)
        for number in ("04", "05", "06", "07"):
            with self.subTest(number=number):
                self.assertIn(tickets[number].path, tickets[number].error)
                self.assertIn("Blocked by", tickets[number].error)
                self.assertFalse(tickets[number].satisfied(set(tickets)))
        self.assertFalse(tickets["08"].satisfied(set()))
        self.assertTrue(tickets["08"].satisfied({"09"}))
        self.assertTrue(tickets["09"].satisfied(set()))

    def test_six_ticket_queue_recomputes_when_a_slot_opens(self):
        tickets = self.publish(
            "", "Blocked by: 01", "Blocked by: 01", "Blocked by: 01",
            "Blocked by: 02 AND 03", "Blocked by: 04 AND 05",
        )
        candidates = {number: (False, 0.0) for number in reversed(tickets)}
        self.assertEqual(ordered(tickets, set(), candidates), ["01"])
        candidates["04"] = (True, 50.0)
        self.assertEqual(ordered(tickets, {"01"}, candidates), ["02", "03", "04"])
        del candidates["03"]
        self.assertEqual(ordered(tickets, {"01", "02"}, candidates), ["04"])
        self.assertEqual(ordered(tickets, {"01", "02", "03"}, candidates), ["04", "05"])

    def test_only_eligible_candidates_compete_on_all_five_keys(self):
        self.write(f"{ISSUES}/09-human.md", "Status: ready-for-human\nPriority: 10")
        tickets = self.publish(
            "", "", "Priority: 1", "", "", "Blocked by: 01 OR 07", "", "Blocked by: 99",
        )
        candidates = {
            "05": (False, 12.5), "04": (False, 12.5), "03": (False, 0.0),
            "02": (True, 1.0), "01": (False, 12.4), "08": (True, 100.0), "09": (True, 10.0),
        }
        self.assertEqual(ordered(tickets, set(), candidates), ["03", "01", "02", "04", "05"])
        self.assertEqual(ordered(tickets, {"07"}, candidates), ["03", "02", "04", "05", "01"])

    def test_duplicate_keeps_requested_path_for_single_ticket_filter(self):
        requested = f"{ISSUES}/01-z.md"
        self.write(f"{ISSUES}/01-a.md", "Status: ready-for-agent")
        self.write(requested, "Status: needs-info")
        ticket = load_tickets(self.root, self.commit(), requested)["01"]
        self.assertEqual(ticket.path, requested)
        self.assertEqual(ticket.status, "needs-info")
        self.assertIn("01-a.md", ticket.error)
        self.assertIn("01-z.md", ticket.error)
