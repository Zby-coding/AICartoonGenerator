import re


REVIEW_INSTRUCTIONS = """只读审查指定提交。首轮在独立上下文核对固定基线至已审提交的完整差异。
返工先对照上轮问题检查增量。批准前由独立上下文完成从固定基线到当前提交的完整复审。
Standards 检查仓库规则、必要性、复用、最小可读改动、文档及音视频耗时、质量与同步证据。
Spec 逐项核对任务卡、规格和验证结果。只输出以下协议正文，字段独占一行，不加围栏。

Scope: FULL 或 Scope: INCREMENTAL。首轮及最终批准用 FULL，增量复审只能提出返工。
Standards: PASS 和 Spec: PASS 各写一次，未通过的轴把 PASS 换成 FAIL。
每个待核销问题沿用原编号。复验逐项写在阻塞段外，格式如下
Verified: R001 | 修复提交的 7 至 40 位十六进制 SHA | PASS | 具体复验命令和结果
PASS 表示核销，PARTIAL 表示有可复验进展，FAIL 表示仍未解决。后两种仍须列入阻塞段。
上轮问题须逐项核销或保留，已核销项可再次复验。非阻塞建议另写 Non-blocking suggestion: 内容。
至少一轴 FAIL 时，用示例中的唯一一对标记集中列出全部阻塞项，每行一个，字段内禁用竖线。
R001 | 严重程度 | 证据 | 需求或规范依据 | 实际影响 | 责任人
编号 R001 至 R999，新增项给出新证据，严重程度用 CRITICAL、HIGH、MEDIUM 或 LOW。
双轴 PASS 且所有问题核销才可批准，批准时省略整个阻塞段。裁决只写一次，独占最后一个非空行。
以下分别为首轮返工及修复后完整复审示例，按实际情况替换。首轮直接批准时省略 Verified 行。
~~~
Scope: FULL
Standards: PASS
Spec: FAIL
AGENT_LOOP_BLOCKING_BEGIN
R001 | HIGH | 改写验收项的用例通过了校验 | Q16 | 原验收条件丢失 | Codex
AGENT_LOOP_BLOCKING_END
AGENT_LOOP_VERDICT: CHANGES_REQUESTED
~~~
~~~
Scope: FULL
Standards: PASS
Spec: PASS
Verified: R001 | abc1234 | PASS | unittest 复验改写验收项触发 ValueError
AGENT_LOOP_VERDICT: APPROVED
~~~
"""


_REQUIRED = {
    "branch": r"\bbranch\b|分支",
    "commit": r"\bcommit\b|提交",
    "files": r"changed files|files changed|变更文件|修改文件",
    "checks": r"(?:commands?|checks?) run|执行结果|测试结果|检查记录|验证记录|检查结果|验证结果|运行.*命令",
    "risks": r"\b(?:deviations?|risks?|open questions?)\b|偏差|风险|待决|未决|边界",
}
_BULLETS = ("Minimality|最小实现", "Documentation|文档", "Media|音视频")


def _normalize(text: str) -> str:
    if not isinstance(text, str):
        raise ValueError("Expected text")
    return text.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")


def _has_evidence(value: str) -> bool:
    detail = re.sub(r"(?i)不适用|无\b|\b(?:N[ ./]*A|not\s+applicable|none)\b", "", value)
    return any(char.isalnum() for char in detail)


def report_body(added: str, *, needs_comments=False) -> str:
    prefix = r"##[ \t]+Comments[ \t]*\n\s*" if needs_comments else ""
    heading = re.match(rf"(?i)\s*{prefix}##[ \t]+Implementation Report\b[^\n]*\n", added)
    if not heading or re.search(r"(?m)^[ \t]*#{1,2}(?:[ \t]|$)", added[heading.end():]):
        raise ValueError("Append exactly one Implementation Report under Comments")
    if re.search(r"(?i)AGENT_LOOP_(?:VERDICT|BLOCKING)|(?:\bverdict|审[查核]结论|裁决)[* \t]*[:：]", added):
        raise ValueError("Implementation reports cannot declare a review decision")
    return added[heading.end():]


def verify_report(previous: str, current: str) -> None:
    previous, current = _normalize(previous), _normalize(current)
    if not current.startswith(previous):
        raise ValueError("Existing ticket content changed")
    added = current[len(previous):]
    if previous and not previous.endswith("\n") and not added.startswith("\n"):
        raise ValueError("Report must start on a new line")
    comments = re.search(r"(?im)^##[ \t]+Comments[ \t]*$", previous)
    report = report_body(added, needs_comments=not comments)
    if added.strip() in previous:
        raise ValueError("The implementation report was already recorded")
    records = re.sub(r"[:：][ \t]*\n[ \t]+", ": ", report)
    fields = "|".join((*_REQUIRED.values(), *_BULLETS))
    records = re.sub(rf"(?im)^(### .+)\n\s*(?!#|- (?:{fields}))", r"\1 ", records)
    for name, labels in _REQUIRED.items():
        if not re.search(rf"(?i)(?:{labels}).*[^\W_]", records):
            raise ValueError(f"Missing report evidence: {name}")
    for labels in _BULLETS:
        values = re.findall(rf"(?im)^[ \t]*-[ \t]+(?:{labels})[ \t]*[:：](.*)$", report)
        if len(values) != 1 or not _has_evidence(values[0]):
            raise ValueError(f"Expected one {labels} bullet with evidence")


def _fields(line: str, count: int) -> list[str]:
    fields = [value.strip() for value in line.split("|")]
    if len(fields) != count or not all(_has_evidence(value) for value in fields):
        raise ValueError(f"Expected {count} populated fields per issue")
    if not re.fullmatch(r"R[0-9]{3}", fields[0]) or fields[0] == "R000":
        raise ValueError("Expected a stable issue ID, R001 through R999")
    return fields


def _verification(value: str, issues: list[str]) -> tuple[str, dict]:
    issue, commit, result, evidence = _fields(value, 4)
    if not re.fullmatch(r"[0-9a-fA-F]{7,40}", commit) or not commit.strip("0"):
        raise ValueError(f"Missing fix SHA for {issue}")
    if result not in ("PASS", "PARTIAL", "FAIL") or (result == "PASS") != (issue not in issues):
        raise ValueError(f"Verification conflicts with the blocking list for {issue}")
    status = r"pass(?:ed)?|fail(?:ed)?|partial|pending|todo|tbd|unverified|not tested|未验证|待验证|未通过|通过|失败"
    if re.fullmatch(rf"(?i)\W*(?:{status})\W*", evidence):
        raise ValueError(f"Expected concrete verification evidence for {issue}")
    return issue, {"commit": commit, "result": result, "evidence": evidence}


def parse_review(text: str) -> dict:
    lines = [line.strip() for line in _normalize(text).split("\n") if line.strip()]
    last = lines.pop() if lines else ""
    marker = re.fullmatch(r"AGENT_LOOP_VERDICT:[ \t]*(APPROVED|CHANGES_REQUESTED)", last)
    if not marker:
        raise ValueError("Expected a standalone verdict on the final nonempty line")
    verdict = marker.group(1)
    markers = re.findall(r"(?i)AGENT_LOOP_(?:BLOCKING|VERDICT)", text)
    if len(markers) != (3 if verdict == "CHANGES_REQUESTED" else 1):
        raise ValueError("Missing, duplicate or conflicting review markers")
    findings = []
    if verdict == "CHANGES_REQUESTED":
        begin = lines.index("AGENT_LOOP_BLOCKING_BEGIN")
        end = lines.index("AGENT_LOOP_BLOCKING_END")
        findings = lines[begin + 1:end]
        if not findings:
            raise ValueError("Expected a nonempty blocking section")
        del lines[begin:end + 1]

    issues = []
    for finding in findings:
        issue, severity, *_ = _fields(finding, 6)
        if issue in issues or severity not in ("CRITICAL", "HIGH", "MEDIUM", "LOW"):
            raise ValueError(f"Duplicate issue or invalid severity: {issue}")
        issues.append(issue)

    headers = {}
    verified = {}
    for line in lines:
        name, _, value = line.partition(":")
        value = value.strip()
        if name == "Verified":
            issue, check = _verification(value, issues)
            if issue in verified:
                raise ValueError(f"Duplicate verification for {issue}")
            verified[issue] = check
        elif name in ("Scope", "Standards", "Spec") and name not in headers:
            headers[name] = value
        elif name != "Non-blocking suggestion" or not value:
            raise ValueError(f"Unexpected or duplicate review field: {name}")
        elif re.search(r"(?i)\b(?:Verdict|Scope|Standards|Spec|Verified)\s*[:：]|\bR[0-9]{3}\s*\|", value):
            raise ValueError("Suggestions cannot contain review fields or blockers")

    scope = headers.get("Scope")
    if scope not in (None, "FULL", "INCREMENTAL") or (scope == "INCREMENTAL" and verdict == "APPROVED"):
        raise ValueError("Approval requires a full review")
    axes = (headers.get("Standards"), headers.get("Spec"))
    if any(result not in ("PASS", "FAIL") for result in axes):
        raise ValueError("Expected PASS or FAIL for Standards and Spec")
    if (verdict == "APPROVED") != (axes == ("PASS", "PASS")):
        raise ValueError("Both Standards and Spec must agree with the verdict")
    return {
        "verdict": verdict,
        "blocking": "\n".join(findings),
        "issues": issues,
        "scope": scope,
        "verified": verified,
        "text": text,
    }


def advance(history: list[dict], decision: dict, max_rounds: int = 10) -> str:
    if type(max_rounds) is not int or not 1 <= max_rounds <= 10:
        raise ValueError("max_rounds must be an integer between 1 and 10")
    if not isinstance(history, list):
        raise ValueError("Expected an ordered list of review decisions")
    known = set()
    pending = set()
    repeated = set()
    for number, record in enumerate([*history, decision], start=1):
        if not isinstance(record, dict):
            raise ValueError("Expected a valid review decision")
        parsed = parse_review(record.get("text"))
        if any(key not in record or record[key] != value for key, value in parsed.items()):
            raise ValueError("Stored decision conflicts with the review text")
        if number == 1 and record["scope"] == "INCREMENTAL":
            raise ValueError("The first review must cover the full diff")
        issues = set(record["issues"])
        verified = record["verified"]
        if verified.keys() - known:
            raise ValueError("Verification references an unknown blocker")
        if pending.difference(issues, verified):
            raise ValueError("A previous blocker disappeared without verification")

        if number > max_rounds or repeated & issues:
            return "escalate"
        if record["verdict"] == "APPROVED":
            if number > 1 and record["scope"] != "FULL":
                raise ValueError("Final approval after rework requires an independent FULL review")
        elif number == max_rounds:
            return "escalate"
        elif number in (3, 5, 7, 9):
            if not any(verified[issue]["result"] != "FAIL" for issue in pending & verified.keys()):
                return "escalate"
        known.update(issues)
        repeated = pending & issues
        pending = issues
    return "approved" if decision["verdict"] == "APPROVED" else "rework"
