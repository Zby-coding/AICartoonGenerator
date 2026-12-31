from __future__ import annotations

from collections import Counter, deque
from dataclasses import dataclass, field
import json
from pathlib import Path, PurePosixPath
import re
import subprocess


@dataclass
class _Condition:
    operator: str
    terms: list[str | _Condition]

    def waiting(self, completed: set[str]) -> set[str]:
        missing = set()
        for term in self.terms:
            unmet = {term} - completed if isinstance(term, str) else term.waiting(completed)
            if self.operator == "OR" and not unmet:
                return set()
            missing.update(unmet)
        return missing


def _dependencies(source: str) -> _Condition:
    if source.lower() in ("none", "无", "无（可立即开始）"):
        return _Condition("AND", [])
    expression = re.sub(
        r"，\s*且\s*([0-9]{2})\s*或\s*([0-9]{2})\s*至少完成一项$", r" AND (\1 OR \2)", source
    )
    expression = re.sub(r"[,，、]", " AND ", expression)
    invalid = ValueError(f"Blocked by: {source}")
    tokens = deque(re.findall(r"[0-9]+|[A-Z]+|\.\.|\S", expression.upper()))

    def take(token: str) -> bool:
        if tokens and tokens[0] == token:
            tokens.popleft()
            return True
        return False

    def number() -> int:
        if not tokens or not re.fullmatch(r"[0-9]{2}", tokens[0]):
            raise invalid
        return int(tokens.popleft())

    def group(operator: str) -> _Condition:
        terms = []
        while True:
            if operator == "OR":
                terms.append(group("AND"))
            elif take("("):
                terms.append(group("OR"))
                if not take(")"):
                    raise invalid
            else:
                first = number()
                last = number() if take("..") else first
                if first > last:
                    raise invalid
                terms.extend(f"{value:02}" for value in range(first, last + 1))
            if not take(operator):
                return _Condition(operator, terms)

    condition = group("OR")
    if tokens:
        raise invalid
    return condition


@dataclass
class Ticket:
    path: str
    number: str
    title: str
    branch: str
    status: str
    content: str
    verdict: str
    reviewed_commit: str
    priority: int = 0
    files: list[str] = field(default_factory=list)
    resources: list[str] = field(default_factory=list)
    checks: list[list[str]] = field(default_factory=list)
    platform: str = ""
    model: str = ""
    effort: str = ""
    error: str = ""
    _blocked_by: str = "无"
    _dependencies: _Condition = field(default_factory=lambda: _Condition("AND", []))

    def satisfied(self, completed: set[str]) -> bool:
        return not self.error and not self._dependencies.waiting(completed)


def _directory(path: PurePosixPath) -> PurePosixPath:
    if path.name.endswith("-SPEC.md"):
        return path.with_name(path.name.removesuffix("-SPEC.md") + "任务卡")
    if path.name == "spec.md":
        return path.parent / "issues"
    if path.suffix == ".md":
        return path.parent
    if path.name == "issues" or path.name.endswith("任务卡"):
        return path
    return path / "issues"


def _history(content: str) -> tuple[str, str]:
    reading = False
    verdict = reviewed = pending = ""
    for line in content.splitlines():
        line = line.strip()
        if line.startswith(("## Comments", "## Review", "## Claude Review")):
            reading = True
            pending = ""
        elif line.startswith("## Implementation Report"):
            reading = False
        elif reading:
            commit = re.fullmatch(
                r"(?:Reviewed commit[:：]|审核\s*SHA[:：]?)\s*`?([0-9a-fA-F]{7,40})`?", line
            )
            decision = re.fullmatch(r"Verdict:\s*(APPROVED|CHANGES[ _]REQUESTED)", line)
            if commit:
                pending = commit[1]
            if decision:
                verdict = decision[1].replace(" ", "_")
                reviewed = pending
                pending = ""
    return verdict, reviewed


_FIELD = re.compile(
    r"^(?:\*\*)?(Status|Blocked by|Module|Action|Priority|Files|Resources|Checks|Platform|Model|Effort)"
    r"\s*(?:[:：]\*\*|\*\*\s*[:：]?|[:：])\s*(.*)$",
    re.IGNORECASE,
)


def _fields(header: str) -> dict[str, str]:
    fields = {}
    for line in header.splitlines():
        match = _FIELD.fullmatch(line.strip())
        if not match:
            continue
        key, value = match[1].lower(), match[2]
        if key in fields:
            raise ValueError(f"重复字段 {match[1]}: {fields[key]} / {line}")
        if not value:
            raise ValueError(f"空字段 {line}")
        if key in ("module", "action") and not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", value):
            raise ValueError(f"无效分支名称 {line}")
        fields[key] = value
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", fields.get("status", "")):
        raise ValueError(f"缺失或无效的 Status: {fields.get('status', '')}")
    return fields


def _strings(values: object) -> bool:
    return isinstance(values, list) and all(
        isinstance(value, str) and "\0" not in value for value in values
    )


def _array(name: str, source: str) -> list:
    try:
        values = json.loads(source)
    except ValueError as exc:
        raise ValueError(f"{name}: {source}") from exc
    if name == "Checks":
        if isinstance(values, list) and all(
            _strings(argv) and argv and argv[0].strip() for argv in values
        ):
            return values
    elif _strings(values):
        return values
    raise ValueError(f"{name}: {source}")


def card_header(content: str) -> str:
    return re.split(r"(?m)^##\s", content.lstrip("\ufeff"), maxsplit=1)[0]


def _parse_ticket(path: PurePosixPath, feature: str, content: str) -> Ticket:
    number, slug = path.stem.split("-", 1)
    header = card_header(content)
    title = re.search(r"(?m)^# (.+)", header)
    verdict, reviewed = _history(content)
    ticket = Ticket(
        path=str(path),
        number=number,
        title=title.group(1).strip() if title else slug,
        branch=f"codex/{feature}/{number}-{slug}",
        status="",
        content=content,
        verdict=verdict,
        reviewed_commit=reviewed,
    )
    try:
        fields = _fields(header)
        module = fields.get("module", feature)
        action = fields.get("action", slug)
        ticket.branch = f"codex/{module}/{number}-{action}"
        ticket.status = fields["status"]
        ticket.platform = fields.get("platform", "")
        ticket.model = fields.get("model", "")
        ticket.effort = fields.get("effort", "")
        priority = fields.get("priority", "0")
        if not re.fullmatch(r"[+-]?[0-9]+", priority):
            raise ValueError(f"Priority: {priority}")
        ticket.priority = int(priority)
        ticket.files = _array("Files", fields.get("files", "[]"))
        ticket.resources = _array("Resources", fields.get("resources", "[]"))
        ticket.checks = _array("Checks", fields.get("checks", "[]"))
        ticket._blocked_by = fields.get("blocked by", "无")
        ticket._dependencies = _dependencies(ticket._blocked_by)
    except (ValueError, RecursionError) as exc:
        ticket.error = f"{path}: {exc}"
    return ticket


def _ancestors(graph: dict[str, set[str]], number: str) -> set[str]:
    pending = graph[number].copy()
    seen = set()
    while pending:
        current = pending.pop()
        seen.add(current)
        pending.update(graph.get(current, set()) - seen)
    return seen


def load_tickets(root: Path, base: str, target: str) -> dict[str, Ticket]:
    requested = PurePosixPath(target.replace("\\", "/"))
    directory = _directory(requested)
    release = re.fullmatch(r"P(\d+)\.(\d+)任务卡", directory.name)
    feature = f"p{release[1]}{release[2]}" if release else directory.parent.name
    entries = subprocess.check_output(["git", "ls-tree", "-z", f"{base}:{directory}"], cwd=root)
    tickets = {}
    paths = {}
    for entry in entries.decode("utf-8").split("\0"):
        metadata, _, name = entry.partition("\t")
        if not re.fullmatch(r"[0-9]{2}-.+\.md", name) or not metadata.startswith("100"):
            continue
        blob = metadata.split()[-1]
        content = subprocess.check_output(["git", "cat-file", "blob", blob], cwd=root).decode("utf-8")
        ticket = _parse_ticket(directory / name, feature, content)
        number = ticket.number
        paths.setdefault(number, []).append(ticket.path)
        if number not in tickets or ticket.path == str(requested):
            tickets[number] = ticket

    graph = {number: ticket._dependencies.waiting(set()) for number, ticket in tickets.items()}
    known = {number for number, names in paths.items() if len(names) == 1}
    for number, ticket in tickets.items():
        if number not in known:
            ticket.error = f"重复编号 {number}: {', '.join(paths[number])}"
        if ticket.error:
            continue
        source = f"{ticket.path} Blocked by: {ticket._blocked_by}"
        missing = graph[number] - known
        if missing:
            ticket.error = f"{source} 引用缺失或重复: {', '.join(sorted(missing))}"
        elif number in _ancestors(graph, number):
            ticket.error = f"{source} 循环依赖"
    return tickets


def current_ticket(root: Path, base: str, path: str) -> Ticket | None:
    ticket = load_tickets(root, base, path).get(PurePosixPath(path).name[:2])
    return ticket if ticket and ticket.path == path else None


def ordered(
    tickets: dict[str, Ticket], completed: set[str], candidates: dict[str, tuple[bool, float]]
) -> list[str]:
    graph = {
        number: ticket._dependencies.waiting(completed)
        for number, ticket in tickets.items()
        if number not in completed and not ticket.error and ticket.status == "ready-for-agent"
    }
    blocked = Counter()
    for number in graph:
        blocked.update(_ancestors(graph, number))
    ready = [number for number in candidates if number in graph and not graph[number]]

    def rank(number: str):
        rework, seconds = candidates[number]
        return -tickets[number].priority, -blocked[number], not rework, -seconds, number

    return sorted(ready, key=rank)
