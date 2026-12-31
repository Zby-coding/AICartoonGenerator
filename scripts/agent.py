import argparse
import json
import math
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
from uuid import uuid4

sys.dont_write_bytecode = True

from agent_loop.delivery import approval_paths, git, mainline_delivery, same_delivery
from agent_loop.publication import observe_ci, refresh_delivery, require_current
from agent_loop.state import Store, validate_budget
from agent_loop.tickets import card_header, current_ticket, load_tickets, ordered
from agent_loop.workflow import drive, model_options, retry_checkpoints


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def arguments():
    parser = Parser()
    actions = parser.add_subparsers(dest="action", required=True)
    for action in ("check", "run", "status", "pause", "resume", "retry", "stop", "report"):
        command = actions.add_parser(action, allow_abbrev=False)
        command.add_argument("--state-dir", type=Path)
        if action in ("check", "run", "resume"):
            command.add_argument("--config", type=Path)
        if action in ("check", "run"):
            command.add_argument("selector")
            command.add_argument("--base-ref", default="master")
            command.add_argument("--max-rounds", type=int, choices=range(1, 11))
            command.add_argument("--publish", action="store_true")
        else:
            command.add_argument("batch", nargs="?")
    return parser.parse_args()


def outside(path, trees):
    if any(path.is_relative_to(tree) for tree in trees):
        raise ValueError(f"运行目录和本机配置必须位于仓库外 {path}")
    return path


def settings(root, base, local):
    project = "scripts/agent.json"
    config = {}
    if git(root, "ls-tree", base, "--", project):
        config = json.loads(git(root, "show", f"{base}:{project}"))
    overrides = json.loads(local.read_text(encoding="utf-8-sig")) if local.is_file() else {}
    if not isinstance(config, dict) or not isinstance(overrides, dict):
        raise ValueError("配置必须是 JSON 对象")
    for key in ("commands", "allowedModels", "resources", "publish"):
        config.pop(key, None)
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(config.get(key), dict):
            config[key].update(value)
        else:
            config[key] = value
    config.pop("publish", None)
    validate_budget(config.get("budget", {}))
    for key in ("commands", "timeouts", "concurrency", "models", "review"):
        if not isinstance(config.get(key, {}), dict):
            raise ValueError(f"{key} 必须是 JSON 对象")
    for name, value in config.get("models", {}).items():
        if not isinstance(value, dict) or any(not isinstance(setting, str) for setting in value.values()):
            raise ValueError(f"无效角色模型 {name}")
    for key in ("allowedModels", "resources", "requiredCI"):
        values = config.get(key, [])
        if not isinstance(values, list) or not all(isinstance(item, str) and item.strip() for item in values):
            raise ValueError(f"{key} 必须是字符串数组")
    for name, value in [*config.get("timeouts", {}).items(),
                        ("retryDelay", config.get("retryDelay", 1))]:
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError(f"无效配置值 {name}")
    if not config.get("requiredCI", ["check"]) or 0 in config.get("timeouts", {}).values():
        raise ValueError("必要 CI 不能为空，超时必须为正数")
    slots = config.setdefault("concurrency", {})
    for role in ("implementation", "review", "test"):
        limit = slots.setdefault(role, 2)
        if type(limit) is not int or limit < 1:
            raise ValueError(f"无效并发数 {role}")
    slots["release"] = 1
    retries = config.setdefault("technicalRetries", 3)
    if type(retries) is not int or not 0 <= retries <= 3:
        raise ValueError("technicalRetries 应在 0 到 3 之间")
    validate_commands(config)
    return config


def validate_commands(config):
    for name, argv in config.get("commands", {}).items():
        if name not in ("codex", "claude", "gh") or not isinstance(argv, list) or not argv or not all(
            isinstance(arg, str) and "\0" not in arg for arg in argv
        ):
            raise ValueError(f"命令必须是非空参数数组 {name}")
        forbidden = {"--yolo", "--sandbox", "-s", "--add-dir", "--trust", "--permission-mode",
                     "--approve-for-me", "danger-full-access", "bypassPermissions"}
        if any(arg.startswith("--dangerous") or arg.split("=")[0] in forbidden for arg in argv):
            raise ValueError(f"命令前缀不能更改审批或沙箱策略 {name}")
        for index, arg in enumerate(argv[1:], 1):
            option = "-c" + arg if argv[index - 1] in ("-c", "--config") else arg
            if (arg.startswith("-m") or arg.partition("=")[0] in ("--model", "--fallback-model")
                    or re.match(r"(?:-c=?|--config=)\s*model\s*=", option)):
                raise ValueError(f"命令前缀不能指定模型 {name}")


def allows_publish(ticket):
    header = card_header(ticket.content).replace("**", "")
    restrictions = re.findall(
        r"(?im)^\s*(?:Publish|Release|Authorization|Permissions|发布|授权)\s*[:：]\s*(.*)$", header
    )
    return all(value.strip().lower() in ("true", "yes", "allow", "publish", "允许") for value in restrictions)


def unavailable(ticket, config, publish=False):
    if not ticket.checks:
        return "缺少已提交的 Checks"
    platform = {"darwin": "macos", "win32": "windows"}.get(sys.platform, sys.platform)
    if ticket.platform.lower() not in ("", "any", platform, sys.platform):
        return f"需要平台 {ticket.platform}"
    missing = set(ticket.resources).difference(config.get("resources", []))
    if missing:
        return f"等待资源 {sorted(missing)}"
    try:
        for role in (("implementation", "review", "release") if publish else ("implementation", "review")):
            model_options(ticket, role, config)
    except ValueError as error:
        return str(error)
    for name in (("codex", "claude", "gh") if publish else ("codex", "claude")):
        program = config.get("commands", {}).get(name, [name])[0]
        if not shutil.which(program):
            return f"找不到命令 {program}"
    return ""


def history(root, info, ticket):
    if ticket.verdict != "APPROVED" and ticket.status != "done":
        if ticket.verdict or re.search(r"(?im)^##\s+(?:Implementation Report|(?:Claude )?Review)\b", ticket.content):
            return {"phase": "manual", "reason": "已有实现或审查记录，待 Claude 核实分支、提交和交接归属"}
        return {}
    try:
        evidence = mainline_delivery(root, info["base"], ticket)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
        detail = (error.stderr or b"").decode("utf-8", errors="replace").strip()
        return {"phase": "manual", "reason": f"请 Claude 核实历史审查 {error} {detail}".strip()}
    if evidence["state"] != "ci":
        return {"phase": "manual", "reason": f"请 Claude 核实历史审查 {evidence['reason']}"}
    return {**evidence, "historical": True, **observe_ci(root, info, evidence["merge_commit"], ticket.path)}


def recent_delivery(root, info, known, observations):
    for path in approval_paths(root, info["base"]):
        if path in known:
            return
        exists = git(root, "ls-tree", info["base"], "--", f":(literal){path}")
        ticket = current_ticket(root, info["base"], path) if exists else None
        evidence = history(root, info, ticket) if ticket else {}
        if not evidence.get("historical"):
            evidence = {"phase": "ci", "release_pending": True, "ci": None, "merge_commit": "",
                        "reason": "最近主线交接待核实：" + evidence.get("reason", "缺少原卡或批准记录")}
        observations[path] = evidence
        return


def preflight(root, info, reader, *, publishing=False):
    selector = info["selector"]
    tickets = load_tickets(root, info["base"], selector)
    single = selector.endswith(".md") and not selector.endswith(("/spec.md", "-SPEC.md"))
    tasks = {}
    candidates = {}
    completed = set()
    observations = {}
    verified = set()
    branches = git(root, "for-each-ref", "--format=%(refname:short)", "refs/heads/codex").splitlines()
    mainline_error = ""
    if info["publish"]:
        try:
            require_current(root, info["target"], info["base"])
        except (ValueError, subprocess.SubprocessError) as error:
            mainline_error = str(error)
    for number, ticket in tickets.items():
        evidence = history(root, info, ticket)
        if evidence.get("historical"):
            verified.add(ticket.path)
        if evidence.get("phase") == "done":
            completed.add(number)
        if single and ticket.path != selector:
            if evidence.get("historical"):
                observations[ticket.path] = evidence
            continue
        prior = reader.prior(ticket.path)
        if prior and (prior["owner"] or prior.get("base") or prior["release_pending"]):
            if prior["phase"] != "done":
                tasks[ticket.path] = {"phase": "existing", "batch_id": prior["batch_id"],
                                      "reason": f"已有批次 {prior['batch_id']} {prior['phase']}"}
                continue
        publish = info["publish"] and allows_publish(ticket)
        if evidence:
            publish = publish and bool(evidence.get("historical"))
            if publish and (reason := unavailable(ticket, info["config"], publish=True)):
                evidence["reason"] = f"历史交付待核实修复环境：{reason}"
                publish = False
            tasks[ticket.path] = {**evidence, "branch": ticket.branch, "publish": publish, "verdict": ticket.verdict,
                                  "rounds": 0, "history": [], "checks": []}
            continue
        reason = ticket.error
        if not reason and ticket.status != "ready-for-agent":
            reason = f"Status: {ticket.status}"
        tree = reader.directory / "worktrees" / ticket.branch.replace("/", "-")
        if not reason and (ticket.branch in branches or tree.exists() or tree.is_symlink()):
            reason = f"请核实同名分支或工作树归属 {ticket.branch} {tree}"
        phase = "blocked" if reason else "ready"
        if not reason:
            reason = unavailable(ticket, info["config"], publish) or (mainline_error if publish else "")
            if reason:
                phase = "environment"
        if not reason and not ticket.satisfied(completed):
            reason = "等待前置任务完成"
            phase = "waiting"
        if not reason:
            candidates[number] = (False, 0)
        tasks[ticket.path] = {"phase": phase, "reason": reason,
                              "publish": publish, "worktree": str(tree),
                              "branch": ticket.branch, "rounds": 0, "history": [], "checks": []}
    if not tasks:
        raise ValueError(f"未找到已提交的任务卡 {selector}")
    ready = [tickets[number].path for number in ordered(tickets, completed, candidates)]
    if info["publish"] or publishing:
        recent_delivery(root, info, verified, observations)
    for path, prior in reader.ci_to_recheck(info, tasks).items():
        if path in observations:
            continue
        if tasks.get(path, {}).get("historical"):
            observations[path] = {}
        else:
            merged = prior["merge_commit"]
            observations[path] = {"merge_commit": merged, **refresh_delivery(root, info, path, merged)}
    plan = {"info": info, "tasks": tasks, "ready": ready, "completed": sorted(completed)}
    pending = {path: value for path, value in observations.items() if value.get("release_pending")}
    if pending:
        plan["mainline_pending"] = pending
    return plan, tickets, observations


def existing_batch(root, reader, plan, tickets):
    owners = {task["batch_id"] for task in plan["tasks"].values() if task["phase"] == "existing"}
    if len(owners) != 1:
        return None
    prior = reader.report(owners.pop())
    info = prior["info"]
    if info["target"] != plan["info"]["target"] or prior["tasks"].keys() != plan["tasks"].keys():
        return None
    if not plan["info"]["publish"] or prior["control"] != "run":
        return prior
    validate_commands(info["config"])
    pinned = load_tickets(root, info["base"], info["selector"])
    store = Store(reader.directory)
    for number, ticket in pinned.items():
        task = prior["tasks"].get(ticket.path)
        if not task or task["owner"] or task.get("publish"):
            continue
        if task["phase"] not in ("approved", "ready", "waiting") and not task.get("historical"):
            continue
        current = tickets.get(number)
        if not current or current.path != ticket.path or current.branch != task["branch"]:
            continue
        if not current.content.startswith(ticket.content) or not allows_publish(current):
            continue
        if task.get("historical"):
            evidence = mainline_delivery(root, plan["info"]["base"], current)
            if not same_delivery(evidence, task):
                continue
            pinned[number] = current
        elif ticket.content != current.content:
            continue
        reason = unavailable(current, info["config"], publish=True)
        if reason:
            store.save(prior["id"], ticket.path, reason=reason)
        else:
            store.save(prior["id"], ticket.path, publish=True, publish_grant=plan["info"]["base"])
    return drive(root, store, prior["id"], pinned, external=plan["completed"])


def task_locations(directory, batch, path, task):
    task["logs"] = str(directory / batch / Path(path).stem)
    task.setdefault("worktree", str(directory / "worktrees" / task["branch"].replace("/", "-")))


def resume(root, store, saved, retry):
    info = saved["info"]
    batch = saved["id"]
    retry_paths = None
    if retry:
        if saved["control"] != "run":
            return store.report(batch)
        retry_paths = retry_checkpoints(store, saved)
        if not retry_paths:
            return store.report(batch)
    tickets = load_tickets(root, info["base"], info["selector"])
    selected = saved["tasks"]
    refresh = set()
    for path, task in selected.items():
        if task.get("historical") and task.get("publish_grant") and task["publish"]:
            granted = current_ticket(root, task["publish_grant"], path)
            if not granted or granted.branch != task["branch"]:
                raise ValueError(f"无法核实原卡发布授权 {path}")
            tickets[granted.number] = granted
        if task["owner"] or retry:
            continue
        if task["phase"] == "environment" and task.get("checkpoint") == "testing":
            store.save(batch, path, phase="testing", reason="")
        elif task["phase"] in ("environment", "existing"):
            refresh.add(path)
    external = set()
    publishing = any(task.get("publish") for task in selected.values())
    if len(selected) < len(tickets) or refresh or store.ci_to_recheck(info, selected):
        latest = git(root, "rev-parse", f"refs/heads/{info['target']}")
        plan, current, observations = preflight(root, {**info, "base": latest}, store, publishing=publishing)
        store.observe_ci(info, observations)
        for number, ticket in current.items():
            path = ticket.path
            if number not in tickets or tickets[number].path != path:
                continue
            if path not in selected:
                if number in plan["completed"]:
                    external.add(number)
                continue
            if path not in refresh:
                continue
            updated = plan["tasks"][path]
            if updated["phase"] == "done":
                if ticket.content != tickets[number].content:
                    updated["publish"] = False
                task_locations(store.directory, batch, path, updated)
                store.save(batch, path, **updated)
            elif selected[path]["phase"] == "environment" and ticket.content == tickets[number].content:
                store.save(batch, path, **updated)
    elif publishing:
        latest = git(root, "rev-parse", f"refs/heads/{info['target']}")
        observations = {}
        recent_delivery(root, {**info, "base": latest}, selected, observations)
        store.observe_ci(info, observations)
    if not retry:
        store.control(batch, "run")
    return drive(root, store, batch, tickets, external=external, retry_paths=retry_paths)


def main():
    args = arguments()
    root = Path(git(Path.cwd(), "rev-parse", "--show-toplevel")).resolve()
    common = Path(git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()
    repo = common.parent
    rows = git(root, "worktree", "list", "--porcelain", "-z").split("\0")
    trees = [Path(row[9:]).resolve() for row in rows if row.startswith("worktree ")]
    branches = {}
    for row in rows:
        if row.startswith("worktree "):
            tree = Path(row[9:]).resolve()
        elif row.startswith("branch refs/heads/"):
            branches[row.removeprefix("branch refs/heads/")] = tree
    directory = outside((args.state_dir or repo.with_name(repo.name + "-agent-state")).resolve(), trees)
    if args.action not in ("check", "run"):
        reader = Store(directory, readonly=True)
        batch = args.batch or reader.latest()
        if not batch:
            raise ValueError("未找到需求批次")
        saved = reader.read(batch)
        info = saved["info"]
        if info["root"] != str(repo):
            raise ValueError("需求批次属于其他仓库")
        if args.action == "status":
            return reader.report(batch)
        store = Store(directory)
        if args.action == "resume" and args.config:
            if not args.batch:
                raise ValueError("调整预算必须指定批次")
            local = outside(args.config.resolve(), trees)
            overrides = json.loads(local.read_text(encoding="utf-8-sig"))
            if not isinstance(overrides, dict):
                raise ValueError("配置必须是 JSON 对象")
            store.raise_budget(batch, overrides.get("budget", {}))
            saved = store.read(batch)
        if args.action in ("pause", "stop"):
            store.control(batch, args.action)
        if args.action in ("resume", "retry"):
            validate_commands(info["config"])
            return resume(branches.get(info["target"], root), store, saved, args.action == "retry")
        return store.report(batch)
    target = args.base_ref
    git(root, "check-ref-format", f"refs/heads/{target}")
    base = git(root, "rev-parse", "--verify", f"refs/heads/{target}")
    selector = (root / args.selector.replace("\\", "/")).resolve().relative_to(root).as_posix()
    root = branches.get(target, root)
    local = outside((args.config or directory / "config.json").resolve(), trees)
    if args.config and not local.is_file():
        raise FileNotFoundError(local)
    config = settings(root, base, local)
    rounds = args.max_rounds or config.get("review", {}).get("maxRounds", 10)
    if type(rounds) is not int or not 1 <= rounds <= 10:
        raise ValueError("maxRounds 应在 1 到 10 之间")
    info = {"root": str(repo), "target": target, "base": base, "selector": selector,
            "publish": args.publish, "config": config, "max_rounds": rounds}
    reader = Store(directory, readonly=True)
    if reader.latest() and reader.read(reader.latest())["info"]["root"] != str(repo):
        raise ValueError("状态目录属于其他仓库")
    plan, tickets, observations = preflight(root, info, reader)
    if args.action == "check":
        return plan
    store = Store(directory)
    store.observe_ci(info, observations)
    prior = existing_batch(root, reader, plan, tickets)
    if prior:
        return prior
    batch = uuid4().hex
    for path, task in plan["tasks"].items():
        if task["phase"] == "existing":
            continue
        task_locations(directory, batch, path, task)
    store.create(batch, info, plan["tasks"])
    return drive(root, store, batch, tickets, external=plan["completed"], initial=True)


if __name__ == "__main__":
    os.environ["GIT_OPTIONAL_LOCKS"] = "0"
    try:
        result = main()
    except (ValueError, KeyError, TypeError, RuntimeError, OSError, sqlite3.Error, subprocess.SubprocessError) as error:
        print(json.dumps({"error": str(error)}))
        sys.exit(2)
    print(json.dumps(result))
