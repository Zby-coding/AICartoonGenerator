from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import subprocess

from .review import report_body
from .tickets import Ticket, current_ticket


def _output(root: Path, *argv: str) -> bytes:
    env = {
        **os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "Never",
        "GIT_ASKPASS": "", "SSH_ASKPASS": "", "GIT_SSH_COMMAND": "ssh -o BatchMode=yes",
        "GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1",
    }
    return subprocess.check_output(
        list(argv), cwd=root, env=env, stdin=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=30
    )


def git(root: Path, *args: str) -> str:
    return _output(root, "git", *args).decode("utf-8").rstrip("\r\n")


def _require_sha(commit: str) -> None:
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError(f"Expected a full commit SHA: {commit}")


def _task_branch(branch: str) -> None:
    slug = r"[a-z0-9]+(?:-[a-z0-9]+)*"
    if not re.fullmatch(rf"codex/{slug}/[0-9]{{2}}-{slug}", branch):
        raise ValueError(f"Invalid task branch: {branch}")


def prepare(root: Path, worktree: Path, branch: str, base: str) -> None:
    _require_sha(base)
    _task_branch(branch)
    worktree = root.absolute() / worktree
    if worktree.exists() or worktree.is_symlink():
        raise FileExistsError(worktree)
    git(root, "worktree", "add", "-b", branch, str(worktree), base)


def _branch(worktree: Path) -> str:
    if git(worktree, "rev-parse", "--show-prefix"):
        raise ValueError(f"Expected a worktree root: {worktree}")
    return git(worktree, "branch", "--show-current")


def _status(worktree: Path) -> str:
    return git(worktree, "status", "--porcelain", "-z", "-uall", "--ignore-submodules=none")


def verify_worktree(worktree: Path, branch: str, ancestor: str) -> str:
    _require_sha(ancestor)
    if not branch or _branch(worktree) != branch:
        raise ValueError(f"Expected {branch} in {worktree}")
    if _status(worktree):
        raise ValueError(f"Dirty worktree: {worktree}")
    head = git(worktree, "rev-parse", "HEAD")
    git(worktree, "merge-base", "--is-ancestor", ancestor, head)
    return head


def _review(reviewed: str, number: int, decision: dict) -> bytes:
    verdict = decision["verdict"]
    blocking = decision["blocking"]
    if type(number) is not int or number < 1 or verdict not in ("APPROVED", "CHANGES_REQUESTED"):
        raise ValueError("Invalid review round or verdict")
    if not isinstance(blocking, str) or bool(blocking.strip()) != (verdict == "CHANGES_REQUESTED"):
        raise ValueError("Blocking findings disagree with verdict")
    if verdict == "APPROVED" and decision.get("issues"):
        raise ValueError("Approval has unresolved issues")
    if any(line.lstrip().startswith(("Verdict:", "## ")) for line in blocking.splitlines()):
        raise ValueError("Blocking findings contain a separate review")
    record = (
        f"\n\n## Review — Claude Code (round {number})\n\n"
        f"Reviewed commit: {reviewed}\nVerdict: {verdict.replace('_', ' ')}\n"
    )
    if blocking.strip():
        record += f"\nBlocking findings:\n\n{blocking}\n"
    return record.encode("utf-8")


def _check_comments(content: bytes) -> None:
    if len(re.findall(rb"(?m)^## Comments[ \t]*\r?$", content.removeprefix(b"\xef\xbb\xbf"))) != 1:
        raise ValueError("Expected one ## Comments section")


def ticket_append(root: Path, path: str, parent: str, tree: str, *, report=False) -> bytes:
    diff = git(root, "diff-tree", "-r", "-z", "--no-renames", "--no-abbrev", parent, tree)
    metadata, _, names = diff.partition("\0")
    if names != path + "\0":
        raise ValueError("Only the original ticket may change")
    old_mode, new_mode, old_blob, new_blob, change = metadata.split()
    if change != "M" or old_mode != ":" + new_mode or new_mode not in ("100644", "100755"):
        raise ValueError("Unexpected ticket mode or change type")
    before = _output(root, "git", "cat-file", "blob", old_blob)
    if not report:
        _check_comments(before)
    after = _output(root, "git", "cat-file", "blob", new_blob)
    if not after.startswith(before):
        raise ValueError("Must append to the original ticket")
    added = after[len(before):]
    if before and not before.endswith(b"\n") and not added.startswith((b"\n", b"\r\n")):
        raise ValueError("Ticket record must start on a new line")
    return added


def record_review(
    worktree: Path, ticket_path: str, reviewed_commit: str, round_number: int, decision: dict
) -> str:
    _require_sha(reviewed_commit)
    branch = _branch(worktree)
    _task_branch(branch)
    record = _review(reviewed_commit, round_number, decision)
    if git(worktree, "rev-parse", "HEAD") != reviewed_commit:
        head = verify_worktree(worktree, branch, reviewed_commit)
        if git(worktree, "show", "-s", "--format=%P", head) != reviewed_commit:
            raise ValueError("Unexpected handoff parents")
        if ticket_append(worktree, ticket_path, reviewed_commit, head) != record:
            raise ValueError("Unexpected review record")
        return head
    path = worktree.resolve() / ticket_path
    if Path(ticket_path).is_absolute() or path.resolve() != path or not path.is_file():
        raise ValueError("Expected a regular ticket inside the worktree")
    entry = git(worktree, "ls-tree", "-z", reviewed_commit, "--", f":(literal){ticket_path}")
    if not entry.startswith("100") or entry.partition("\t")[2] != ticket_path + "\0":
        raise ValueError("Expected the original tracked ticket")
    source = f"{reviewed_commit}:{ticket_path}"
    original = _output(worktree, "git", "cat-file", "--filters", source)
    _check_comments(original)
    crlf = False
    if b"\r\n" in original:
        blob = _output(worktree, "git", "cat-file", "blob", source)
        crlf = original != blob and original == blob.replace(b"\n", b"\r\n")
        if crlf:
            original = blob
    append = record.replace(b"\n", b"\r\n") if crlf else record
    status = _status(worktree)
    content = path.read_bytes()
    if status:
        suffix = record if content.endswith(record) else append
        if status not in (f" M {ticket_path}\0", f"M  {ticket_path}\0") or not content.endswith(suffix):
            raise ValueError(f"Unexpected changes in {worktree}")
        content = content[:-len(suffix)]
    if crlf:
        content = content.replace(b"\r\n", b"\n")
    if content != original:
        raise ValueError("Original ticket changed")
    if not status:
        with path.open("ab") as ticket:
            ticket.write(append)
    git(worktree, "add", "--", f":(literal){ticket_path}")
    tree = git(worktree, "write-tree")
    if ticket_append(worktree, ticket_path, reviewed_commit, tree) != record:
        raise ValueError("Unexpected staged review record")
    git(worktree, "commit", "-m", f"docs: record Claude review round {round_number}")
    head = verify_worktree(worktree, branch, reviewed_commit)
    if git(worktree, "show", "-s", "--format=%P %T", head) != f"{reviewed_commit} {tree}":
        raise ValueError("Unexpected handoff parents or tree")
    return head


def _approval(root: Path, path: str, reviewed: str, head: str, *, legacy: bool = False) -> str:
    _require_sha(reviewed)
    _require_sha(head)
    parents, tree = git(root, "show", "-s", "--format=%P %T", head).rsplit(" ", 1)
    if parents != reviewed:
        raise ValueError("Expected exactly the reviewed parent")
    record = ticket_append(root, path, reviewed, head).decode("utf-8")
    pattern = rf"\n\n## Review — Claude Code \(round [1-9][0-9]*\)\n\nReviewed commit: {reviewed}\n"
    if legacy:
        record = record.replace("\r\n", "\n")
        axis = r"(?:(?:通过|PASS)\n+|\*\*通过，0 项阻塞。\*\*\n\n(?:- [^\n]+\n)+\n)"
        pattern = (
            r"\n+## (?:Review — Claude Code|Claude Review)(?: \(round [1-9][0-9]*\))?\n+"
            rf"(?:Reviewed commit[:：]|审核\s*SHA[:：]?) *(?:{reviewed}|`{reviewed}`)\n+"
            rf"(?:## Standards\n+{axis}## Spec\n+{axis})?"
        )
    if not re.fullmatch(pattern + "Verdict: APPROVED\n", record):
        raise ValueError("Expected an approval for the reviewed SHA")
    return tree


def approval_paths(root: Path, base: str):
    paths = git(root, "log", "--first-parent", "--diff-merges=first-parent", "--format=", "--name-only", "-z",
                "-G", "^Verdict:[[:space:]]*APPROVED", base, "--", ":(glob).scratch/*/issues/[0-9][0-9]-*.md",
                ":(glob)asset/docs/04-规格与任务/P*.*任务卡/[0-9][0-9]-*.md")
    return dict.fromkeys(paths.split("\0")[:-1])


def latest_change(root: Path, base: str, path: str) -> str:
    return git(root, "log", "--first-parent", "-1", "--format=%H", base, "--", f":(literal){path}")


def same_delivery(evidence: dict, task: dict) -> bool:
    return evidence.get("state") == "ci" and all(
        evidence[key] == task[key] for key in ("reviewed_commit", "head_commit", "merge_commit")
    )


def mainline_delivery(root: Path, base: str, ticket: Ticket) -> dict:
    revision = base
    if ticket.verdict == "APPROVED" and not ticket.error:
        changes = git(root, "log", "--first-parent", "--format=%H %P", base, "--", f":(literal){ticket.path}")
        for change in changes.splitlines():
            commit, *parents = change.split()
            if len(parents) != 1:
                break
            try:
                added = ticket_append(root, ticket.path, parents[0], commit).decode("utf-8")
                if not report_body(added.replace("\r\n", "\n")).strip():
                    break
            except ValueError:
                break
            revision = parents[0]
    if revision != base:
        ticket = current_ticket(root, revision, ticket.path)
    return historical(root, revision, ticket)


def current_delivery(root: Path, base: str, path: str) -> dict:
    ticket = current_ticket(root, base, path)
    return mainline_delivery(root, base, ticket) if ticket else {}


def newer_delivery(root: Path, base: str, path: str, merged: str) -> dict:
    if merged and latest_change(root, base, path) == merged:
        return {}
    evidence = current_delivery(root, base, path)
    if evidence.get("merge_commit") == merged:
        return {}
    if evidence.get("state") != "ci" or (merged and not _contains(root, evidence["merge_commit"], merged)):
        raise ValueError(f"原卡最新交接待核实 {path}：{evidence.get('reason', '缺少可验证的主线交付')}")
    return evidence


def historical(root: Path, base: str, ticket: Ticket) -> dict:
    try:
        _require_sha(base)
        content = _output(root, "git", "cat-file", "blob", f"{base}:{ticket.path}")
        if content != ticket.content.encode("utf-8") or ticket.error:
            raise ValueError(ticket.error or "Ticket differs from the pinned revision")
        if ticket.verdict != "APPROVED":
            if ticket.status == "done":
                raise ValueError("Missing approval")
            return {"state": "unreviewed"}
        reviewed = ticket.reviewed_commit
        merged, *parents = git(
            root, "log", "--first-parent", "-1", "--format=%H %P", base, "--", f":(literal){ticket.path}"
        ).split()
        if len(parents) not in (1, 2):
            raise ValueError("Ambiguous mainline history")
        head = merged if len(parents) == 1 else parents[1]
        tree = _approval(root, ticket.path, reviewed, head, legacy=True)
        if head != merged:
            if not _contains(root, reviewed, parents[0]):
                raise ValueError("Reviewed commit does not include the previous mainline")
            if git(root, "rev-parse", f"{merged}^{{tree}}") != tree:
                raise ValueError("Unexpected merge tree")
    except ValueError as exc:
        return {"state": "manual", "reason": str(exc)}
    return {"state": "ci", "reviewed_commit": reviewed, "head_commit": head, "merge_commit": merged}


@dataclass(frozen=True)
class Release:
    worktree: Path
    branch: str
    base: str
    ticket_path: str
    reviewed_commit: str
    head_commit: str = ""
    main: str = "master"


def _remote(root: Path, branch: str) -> str:
    ref = f"refs/heads/{branch}"
    git(root, "check-ref-format", ref)
    result = git(root, "ls-remote", "--refs", "origin", ref)
    if not result:
        return ""
    commit, name = result.split("\t")
    if name != ref:
        raise ValueError(f"Unexpected remote ref: {name}")
    _require_sha(commit)
    return commit


def prepare_repair(root: Path, worktree: Path, branch: str, handoff: str, *, owned: bool) -> None:
    _task_branch(branch)
    _require_sha(handoff)
    if worktree.is_symlink() or (worktree.exists() and not owned):
        raise ValueError(f"原卡工作树已被占用 {worktree}")
    if _remote(root, branch) not in ("", handoff):
        raise ValueError(f"远端任务分支已变化 {branch}")
    if owned:
        identity = ("rev-parse", "--path-format=absolute", "--git-common-dir")
        if git(root, *identity) != git(worktree, *identity):
            raise ValueError(f"原卡工作树属于其他仓库 {worktree}")
        return
    local = git(root, "for-each-ref", "--format=%(objectname)", f"refs/heads/{branch}")
    if not local:
        prepare(root, worktree, branch, handoff)
    elif local == handoff:
        git(root, "worktree", "add", "--", str(worktree), branch)
    else:
        raise ValueError(f"本地任务分支已变化 {branch}")


def _contains(root: Path, tip: str, commit: str) -> bool:
    try:
        git(root, "merge-base", "--is-ancestor", commit, tip)
    except subprocess.CalledProcessError as exc:
        if exc.returncode != 1:
            raise
        return False
    return True


def release_state(
    root: Path, release: Release, *, authorized: bool = False, merge_commit: str = ""
) -> dict:
    if not release.head_commit:
        return {"state": "handoff"}
    if authorized is not True:
        return {"state": "await_authorization"}
    _task_branch(release.branch)
    identity = ("rev-parse", "--path-format=absolute", "--git-common-dir")
    if release.main == release.branch or git(root, *identity) != git(release.worktree, *identity):
        raise ValueError("Expected separate main and task worktrees of the same repository")
    local = verify_worktree(root, release.main, release.base)
    current = verify_worktree(release.worktree, release.branch, release.base)
    task = release.head_commit
    tree = _approval(root, release.ticket_path, release.reviewed_commit, task)
    remote = _remote(root, release.main)
    if not remote:
        raise ValueError("Missing remote mainline")
    if current != task:
        parents = git(root, "show", "-s", "--format=%P", current)
        if not merge_commit and remote == local != release.base and parents == f"{task} {local}":
            return {"state": "recheck", "base": local, "head_commit": current}
        raise ValueError("Task branch moved")
    if _contains(root, local, task):
        history = git(
            root, "log", "--first-parent", "--reverse", "--format=%H %P %T", f"{release.base}..{local}"
        )
        merged, _, evidence = history.partition("\n")[0].partition(" ")
        if evidence != f"{release.base} {task} {tree}" or (merge_commit and merged != merge_commit):
            raise ValueError("Expected exact merge parents, tree and SHA")
        if _contains(root, remote, merged):
            return {"state": "ci", "merge_commit": merged}
        if local != merged or remote != release.base:
            raise ValueError("Unexpected local or remote tip before push")
        return {
            "state": "push", "merge_commit": merged,
            "prompt": (
                f"核实批次授权、干净主线 {release.main}@{merged}、{release.branch}@{task} 与 "
                f"origin/{release.main}@{remote}。一致时仅执行 git push origin {merged}:refs/heads/{release.main}。"
            ),
        }
    if merge_commit or remote != local:
        raise ValueError("Mainline moved")
    if local != release.base:
        return {
            "state": "integrate", "base": local,
            "prompt": (
                f"核实整合授权、主线及 origin/{release.main}@{local} 与干净任务分支 {release.branch}@{task}。"
                f"仅在任务工作树 {release.worktree} 用 git merge --no-ff {local} 整合，"
                "遇业务冲突停止。新提交交控制器重新测试与审查。"
            ),
        }
    return {
        "state": "merge",
        "prompt": (
            f"核实批次授权、原卡 {release.ticket_path}、干净主线 {release.main}@{local} 与 "
            f"{release.branch}@{task}。确认唯一父为 {release.reviewed_commit} 且仅追加批准记录。"
            f"一致时仅在 {release.main} 执行 git merge --no-ff {task}，遇到差异停止。"
        ),
    }


def workflow_runs(root: Path, main: str, commit: str, *, command=("gh",)) -> list[dict]:
    output = _output(
        root, *command, "api", "repos/{owner}/{repo}/actions/runs", "--method", "GET", "--paginate", "--slurp",
        "-f", f"branch={main}", "-f", f"head_sha={commit}", "-f", "event=push", "-f", "per_page=100",
    )
    pages = json.loads(output)
    runs = [run for page in pages for run in page["workflow_runs"]]
    if not pages or any(page["total_count"] != len(runs) for page in pages):
        raise ValueError("Incomplete workflow run list")
    return runs


def _latest(previous: dict | None, run: dict) -> dict:
    keys = ("workflow_id", "id", "run_attempt")
    if any(type(run.get(key)) is not int or run[key] < 1 for key in keys):
        raise ValueError("Missing workflow, run or attempt ID")
    if previous is None:
        return run
    if run["workflow_id"] != previous["workflow_id"]:
        raise ValueError("Multiple workflows match one required name")
    version = run["id"], run["run_attempt"]
    prior = previous["id"], previous["run_attempt"]
    if version == prior and run != previous:
        raise ValueError("Conflicting results for the same run attempt")
    return run if version > prior else previous


def ci_status(root: Path, main: str, merge_commit: str, required=("check",), *, runner=workflow_runs,
              ticket_path: str = "") -> dict:
    _require_sha(merge_commit)
    if isinstance(required, str):
        required = (required,)
    required = set(required)
    if not required or not all(isinstance(name, str) and name.strip() for name in required):
        raise ValueError("Expected required workflow names or paths")
    remote = _remote(root, main)
    if not remote or merge_commit not in git(root, "rev-list", "--first-parent", remote).splitlines():
        raise ValueError("Delivery is missing from the remote mainline")
    if ticket_path and newer_delivery(root, remote, ticket_path, merge_commit):
        raise ValueError(f"远端原卡已有其他变更 {ticket_path}")
    checks = {}
    for run in runner(root, main, merge_commit):
        if run["event"] != "push" or run["head_branch"] != main or run["head_sha"] != merge_commit:
            continue
        for name in required.intersection((run["name"], run["path"])):
            checks[name] = _latest(checks.get(name), run)
    completed = [run["conclusion"] for run in checks.values() if run["status"] == "completed"]
    if len(completed) != len(required) or any(result not in ("success", "failure") for result in completed):
        state = "pending"
    else:
        state = "reopen" if "failure" in completed else "done"
    return {"state": state, "merge_commit": merge_commit, "checks": checks}


def cleanup_state(
    root: Path, release: Release, merge_commit: str, required=("check",), *,
    authorized: bool = False, runner=workflow_runs,
) -> dict:
    if authorized is not True:
        return {"state": "await_authorization"}
    _require_sha(merge_commit)
    published = release_state(root, release, authorized=True, merge_commit=merge_commit)
    if published["state"] != "ci":
        raise ValueError("Expected the published merge before cleanup")
    result = ci_status(root, release.main, merge_commit, required, runner=runner, ticket_path=release.ticket_path)
    if result["state"] != "done":
        return result
    remote = _remote(root, release.main)
    for commit in (release.reviewed_commit, release.head_commit, merge_commit):
        git(root, "merge-base", "--is-ancestor", commit, remote)
    task = _remote(root, release.branch)
    if not task:
        return {"state": "absent", "merge_commit": merge_commit}
    current = verify_worktree(release.worktree, release.branch, release.base)
    if task != release.head_commit or current != task:
        raise ValueError("Local or remote task branch moved")
    ref = f"refs/heads/{release.branch}"
    return {
        "state": "cleanup", "merge_commit": merge_commit,
        "prompt": (
            f"核实清理授权、origin/{release.main}@{remote} 包含 {merge_commit} 且该提交的必要 CI 全部通过。"
            f"仅清理仍指向 {task} 的远端任务分支，缺失即跳过，变化则停止。"
            f"执行 git push --force-with-lease={ref}:{task} origin :{ref} 后复查该引用已不存在。"
        ),
    }
