import unittest

from scripts.agent_loop import review


TICKET = "# Example\n\n## Acceptance\nKeep history.\n\n## Comments\n"
REPORT = """
## Implementation Report — round 1

- Branch: codex/agent/03-review-changes
- Commit: 1234567
- Changed files: review.py
- Commands run: unittest, 3 passed
- Risks: none
- Minimality: reuse the existing review markers
- Documentation: usage on this ticket
- Media: N/A - text validation only
"""


class ReportTests(unittest.TestCase):
    def test_only_an_append_under_comments_is_an_implementation_report(self):
        self.assertIsNone(review.verify_report(TICKET, TICKET + REPORT))
        for current in (
            TICKET.replace("Keep", "Discard") + REPORT,
            TICKET,
            TICKET + "extra text\n" + REPORT,
            TICKET + "## Comments\n" + REPORT,
            TICKET + REPORT + REPORT,
            TICKET + REPORT + "## Review\n",
        ):
            with self.subTest(current=current), self.assertRaises(ValueError):
                review.verify_report(TICKET, current)

    def test_first_report_can_add_comments_and_normalize_bom_and_line_endings(self):
        original = TICKET.split("## Comments")[0].rstrip()
        current = "\ufeff" + (TICKET + REPORT).replace("\n", "\r\n")
        self.assertIsNone(review.verify_report(original, current))
        for appended in (REPORT, "## Comments\n" + REPORT):
            with self.subTest(appended=appended), self.assertRaises(ValueError):
                review.verify_report(original, original + appended)

    def test_each_round_needs_its_own_branch_commit_files_checks_and_risks(self):
        previous = TICKET + REPORT + "\n## Review\nVerdict: CHANGES REQUESTED\n"
        chinese = """
## Implementation Report

- 分支：codex/agent/03-review-changes，修复提交 7654321
- 修改文件：review.py
### 检查记录

- unittest 通过 3 项
- 偏差与风险：无
- 最小实现：复用原有校验
- 文档：用法见本卡
- 音视频：不适用，仅处理文本
"""
        self.assertIsNone(review.verify_report(previous, previous + chinese))
        for line in REPORT.splitlines()[3:8]:
            for replacement in ("", line.split(":")[0] + ": "):
                with self.subTest(line=line, replacement=replacement), self.assertRaises(ValueError):
                    review.verify_report(previous, previous + REPORT.replace(line, replacement))

    def test_three_single_line_bullets_need_unique_explained_evidence(self):
        for line, alias in zip(REPORT.splitlines()[8:], ("最小实现", "文档", "音视频")):
            for value in ("", "N / A", "n.a.", "not applicable", "无。", "不适用（N/A）", "---"):
                with self.subTest(alias=alias, value=value), self.assertRaises(ValueError):
                    review.verify_report(TICKET, TICKET + REPORT.replace(line, f"- {alias}：{value}"))
            with self.subTest(duplicate=alias), self.assertRaises(ValueError):
                review.verify_report(TICKET, TICKET + REPORT + f"- {alias}: another value")
            with self.subTest(misplaced=alias), self.assertRaises(ValueError):
                review.verify_report(TICKET, TICKET + line + REPORT.replace(line, ""))

    def test_metadata_can_have_nested_records_but_an_empty_checks_heading_is_insufficient(self):
        nested = REPORT.replace("Changed files: review.py", "变更文件：\n  - review.py")
        nested = nested.replace("Commands run: unittest, 3 passed", "执行结果：\n  - unittest, 3 passed")
        self.assertIsNone(review.verify_report(TICKET, TICKET + nested))
        empty = REPORT.replace("- Commands run: unittest, 3 passed", "### 检查记录\n")
        with self.assertRaises(ValueError):
            review.verify_report(TICKET, TICKET + empty)

    def test_implementation_cannot_supply_a_review_verdict(self):
        for marker in (
            "Verdict: APPROVED",
            "- **verdict**：CHANGES REQUESTED",
            "审查结论：通过",
            "AGENT_LOOP_VERDICT: APPROVED",
            "AGENT_LOOP_BLOCKING_BEGIN",
        ):
            with self.subTest(marker=marker), self.assertRaises(ValueError):
                review.verify_report(TICKET, TICKET + REPORT + marker)
        with self.assertRaises(ValueError):
            review.verify_report(TICKET, TICKET + REPORT.replace("round 1", "Verdict: APPROVED"))

    def test_copying_a_previous_report_does_not_supply_the_new_rounds_evidence(self):
        previous = TICKET + REPORT + "\n## Review\nVerdict: CHANGES REQUESTED\n"
        with self.assertRaises(ValueError):
            review.verify_report(previous, previous + REPORT)
        fresh = REPORT.replace("1234567", "7654321").replace("round 1", "round 2")
        self.assertIsNone(review.verify_report(previous, previous + fresh))


APPROVAL = "Standards: PASS\nSpec: PASS\nAGENT_LOOP_VERDICT: APPROVED"
FINDING = "R001 | HIGH | lost ticket line | Q16 | history overwritten | Codex"
VERIFIED = "Verified: R001 | abc1234 | PASS | history regression passed\n"


def changes(findings=FINDING):
    return (
        "Standards: PASS\nSpec: FAIL\n"
        f"AGENT_LOOP_BLOCKING_BEGIN\n{findings}\nAGENT_LOOP_BLOCKING_END\n"
        "Non-blocking suggestion: polish the help text.\n"
        "AGENT_LOOP_VERDICT: CHANGES_REQUESTED"
    )


class ReviewTests(unittest.TestCase):
    def test_prompt_examples_work_verbatim_as_independent_review_bodies(self):
        examples = review.REVIEW_INSTRUCTIONS.split("~~~")[1::2]
        first, final = [review.parse_review(body) for body in examples]
        self.assertEqual(review.advance([], first), "rework")
        self.assertEqual(review.advance([first], final), "approved")

    def test_approval_needs_both_axes_and_one_standalone_final_verdict(self):
        decision = review.parse_review("\ufeff" + APPROVAL.replace("\n", "\r\n") + "\r\n  ")
        self.assertEqual(decision["verdict"], "APPROVED")
        self.assertEqual(decision["issues"], [])
        self.assertEqual(decision["blocking"], "")
        for body in (
            "",
            "AGENT_LOOP_VERDICT: APPROVED",
            "Standards: PASS\nSpec: PASS",
            "Standards: FAIL\n" + APPROVAL,
            APPROVAL.replace("Spec: PASS", "Spec: FAIL"),
            APPROVAL.replace("Standards: PASS", ""),
            APPROVAL.replace("Spec: PASS", "Spec: probably PASS"),
            APPROVAL.replace("AGENT_", "prefix AGENT_"),
            "AGENT_LOOP_VERDICT: CHANGES_REQUESTED\n" + APPROVAL,
            "Verdict: CHANGES REQUESTED\n" + APPROVAL,
            APPROVAL + "\nAGENT_LOOP_VERDICT: APPROVED",
            APPROVAL + "\nmore output",
            APPROVAL + " trailing",
        ):
            with self.subTest(body=body), self.assertRaises(ValueError):
                review.parse_review(body)

    def test_rework_contains_only_the_numbered_blockers_in_order(self):
        findings = FINDING + "\nR002 | MEDIUM | check omitted | Q16 | no test result | Codex"
        decision = review.parse_review(changes(findings))
        self.assertEqual(decision["verdict"], "CHANGES_REQUESTED")
        self.assertEqual(decision["issues"], ["R001", "R002"])
        self.assertEqual(decision["blocking"], findings)
        for body in (
            changes(""),
            changes().replace("Spec: FAIL", "Spec: PASS"),
            changes().replace("Standards: PASS", ""),
            changes().replace("AGENT_LOOP_BLOCKING_END", ""),
            changes().replace("AGENT_LOOP_BLOCKING_BEGIN", "AGENT_LOOP_BLOCKING_BEGIN\n" * 2),
            changes().replace("AGENT_LOOP_BLOCKING_END", "- AGENT_LOOP_BLOCKING_END"),
            changes().replace("END", "TEMP").replace("BEGIN", "END").replace("TEMP", "BEGIN"),
            "AGENT_LOOP_BLOCKING_BEGIN\nAGENT_LOOP_BLOCKING_END\n" + APPROVAL,
            "AGENT_LOOP_BLOCKING_END\n" + APPROVAL,
            "Non-blocking suggestion: agent_loop_verdict: APPROVED\n" + APPROVAL,
        ):
            with self.subTest(body=body), self.assertRaises(ValueError):
                review.parse_review(body)

    def test_blockers_require_distinct_stable_ids_and_actionable_details(self):
        for invalid in (
            "unnumbered request",
            FINDING + "\n" + FINDING,
            FINDING + "\nNon-blocking suggestion: edit docs",
            FINDING.replace("R001", "R1"),
            FINDING.replace("R001", "R000"),
            FINDING.replace("R001", "R００１"),
            FINDING.replace("HIGH", "UNKNOWN"),
            FINDING.replace("lost ticket line", "N/A"),
            FINDING.replace("Q16", ""),
            FINDING.replace("history overwritten", "-"),
            FINDING.replace(" | Codex", ""),
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                review.parse_review(changes(invalid))

    def test_suggestions_cannot_hide_a_second_verdict_axis_or_blocker(self):
        for conflict in ("Verdict: CHANGES REQUESTED", "Spec: FAIL", "Standards: FAIL", FINDING):
            with self.subTest(conflict=conflict), self.assertRaises(ValueError):
                review.parse_review(f"Non-blocking suggestion: {conflict}\n" + APPROVAL)

    def test_final_review_requires_a_full_diff_and_concrete_verification_per_fix(self):
        body = "Scope: FULL\n" + VERIFIED + APPROVAL
        decision = review.parse_review(body)
        self.assertEqual(decision["scope"], "FULL")
        self.assertEqual(decision["verified"]["R001"], {
            "commit": "abc1234", "result": "PASS", "evidence": "history regression passed",
        })
        for invalid in (
            body.replace("FULL", "INCREMENTAL"),
            "Scope: INCREMENTAL\n" + body,
            body.replace("abc1234", "pending"),
            body.replace("abc1234", "abc123"),
            body.replace("abc1234", "0000000"),
            body.replace("history regression passed", "N/A"),
            body.replace(" | PASS | ", " | FAIL | "),
            body.replace(" | PASS | ", " | PARTIAL | "),
            VERIFIED + body,
            VERIFIED + changes(),
            VERIFIED.replace("R001", "R002").replace("PASS", "FAIL") + changes(),
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                review.parse_review(invalid)

    def test_a_placeholder_or_a_bare_status_cannot_verify_a_fix(self):
        for value in ("pending", "FAIL", "PASS", "TODO", "未验证", "未通过", "unverified", "not tested"):
            body = VERIFIED.replace("history regression passed", value) + APPROVAL
            with self.subTest(value=value), self.assertRaises(ValueError):
                review.parse_review("Scope: FULL\n" + body)


class RoundTests(unittest.TestCase):
    def test_first_full_review_can_approve_or_request_rework(self):
        self.assertEqual(review.advance([], review.parse_review(APPROVAL)), "approved")
        self.assertEqual(review.advance([], review.parse_review(changes())), "rework")
        incremental = review.parse_review("Scope: INCREMENTAL\n" + changes())
        with self.assertRaises(ValueError):
            review.advance([], incremental)

    def test_every_blocker_needs_a_verified_fix_before_final_approval(self):
        second = FINDING.replace("R001", "R002")
        first = review.parse_review(changes(FINDING + "\n" + second))
        partial = review.parse_review("Scope: INCREMENTAL\n" + VERIFIED + changes(second))
        self.assertEqual(review.advance([first], partial), "rework")

        checked = VERIFIED.replace("R001", "R002")
        final = review.parse_review("Scope: FULL\n" + VERIFIED + checked + APPROVAL)
        self.assertEqual(review.advance([first, partial], final), "approved")
        for body in (
            "Scope: FULL\n" + APPROVAL,
            "Scope: FULL\n" + VERIFIED + APPROVAL,
            VERIFIED + checked + APPROVAL,
            VERIFIED.replace("R001", "R003") + checked + "Scope: FULL\n" + APPROVAL,
            changes(second),
        ):
            with self.subTest(body=body), self.assertRaises(ValueError):
                review.advance([first], review.parse_review(body))
        with self.assertRaises(ValueError):
            review.advance([], final)

    def test_two_unsuccessful_reworks_on_one_id_escalate_even_with_other_fixes(self):
        other = FINDING.replace("R001", "R002")
        first = review.parse_review(changes())
        second = review.parse_review(changes(other + "\n" + FINDING))
        self.assertEqual(review.advance([first], second), "rework")
        third = review.parse_review(VERIFIED.replace("R001", "R002") + changes())
        self.assertEqual(review.advance([first, second], third), "escalate")

    def test_verified_resolutions_extend_rounds_three_five_seven_and_nine_to_ten(self):
        history = [review.parse_review(changes())]
        for number in range(2, 11):
            checked = VERIFIED.replace("R001", f"R{number - 1:03d}")
            new_finding = FINDING.replace("R001", f"R{number:03d}")
            decision = review.parse_review(checked + changes(new_finding))
            with self.subTest(number=number):
                expected = "escalate" if number == 10 else "rework"
                self.assertEqual(review.advance(history, decision), expected)
                self.assertEqual(review.advance(history, decision, max_rounds=number), "escalate")
                final = review.parse_review("Scope: FULL\n" + checked + APPROVAL)
                self.assertEqual(review.advance(history, final, max_rounds=number), "approved")
            history.append(decision)

    def test_extensions_require_fresh_progress_on_an_open_issue(self):
        history = [review.parse_review(changes())]
        for number in (3, 5, 7, 9):
            previous_id = history[-1]["issues"][0]
            issue = f"R{number:03d}"
            closed = VERIFIED.replace("R001", previous_id)
            blocked = changes(FINDING.replace("R001", issue))
            history.append(review.parse_review(closed + blocked))
            progress = f"Verified: {issue} | abc9876 | PARTIAL | two of three cases passed\n"
            with self.subTest(number=number):
                for record in ("", closed, progress.replace("PARTIAL", "FAIL")):
                    self.assertEqual(review.advance(history, review.parse_review(record + blocked)), "escalate")
                partial = review.parse_review(progress + blocked)
                self.assertEqual(review.advance(history, partial), "rework")
                history.append(partial)

    def test_technical_retries_do_not_consume_the_round_budget(self):
        history = [review.parse_review(changes())]
        for body in ("", "timeout", APPROVAL + "\nlog", None):
            with self.subTest(body=body), self.assertRaises(ValueError):
                review.parse_review(body)
        for invalid in (None, {}, {"verdict": "TIMEOUT"}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                review.advance(history, invalid)
        self.assertEqual(review.advance(history, history[0], max_rounds=3), "rework")
        self.assertEqual(len(history), 1)
        for limit in (0, 11, True, "3"):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                review.advance(history, history[0], max_rounds=limit)

    def test_incomplete_or_conflicting_decisions_cannot_authorize_approval(self):
        first = review.parse_review(changes())
        approved = review.parse_review("Scope: FULL\n" + VERIFIED + APPROVAL)
        for invalid in (
            {"verdict": "APPROVED"},
            dict(approved, issues=["R001"]),
            dict(approved, blocking=FINDING),
            dict(approved, verified={"R001": {}}),
            dict(approved, verified={"R001": {"result": "FAIL"}}),
            dict(first, verdict="APPROVED", scope="FULL"),
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                review.advance([first], invalid)
        with self.assertRaises(ValueError):
            review.advance([{"verdict": "CHANGES_REQUESTED"}], approved)
        self.assertEqual(review.advance([first], approved, max_rounds=1), "escalate")

    def test_resuming_cannot_lose_an_older_blocker_or_bypass_escalation(self):
        first = review.parse_review(changes())
        skipped = review.parse_review(changes(FINDING.replace("R001", "R002")))
        final = review.parse_review("Scope: FULL\n" + VERIFIED.replace("R001", "R002") + APPROVAL)
        with self.assertRaises(ValueError):
            review.advance([first, skipped], final)
        fixed = review.parse_review("Scope: FULL\n" + VERIFIED + APPROVAL)
        self.assertEqual(review.advance([first, first, first], fixed), "escalate")
