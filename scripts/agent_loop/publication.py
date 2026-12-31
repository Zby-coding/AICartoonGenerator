from functools import partial
import json
import subprocess
import time

from . import delivery


def require_current(root, main, base):
    head = delivery.verify_worktree(root, main, base)
    ref = f"refs/heads/{main}"
    if head != base or delivery.git(root, "ls-remote", "--refs", "origin", ref) != f"{head}\t{ref}":
        raise ValueError(f"需要本地主线与 origin/{main} 同步")


def ci_options(config):
    options = {"required": config.get("requiredCI", ["check"])}
    command = config.get("commands", {}).get("gh")
    if command:
        options["runner"] = partial(delivery.workflow_runs, command=command)
    return options


def ci_phase(ci):
    return {"done": "done", "pending": "ci", "reopen": "reopened"}[ci["state"]]


def observe_ci(root, info, merged, path):
    try:
        ci = delivery.ci_status(root, info["target"], merged, ticket_path=path, **ci_options(info["config"]))
        phase = ci_phase(ci)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as error:
        return {"phase": "ci", "ci": None, "release_pending": True, "reason": f"主线 CI 待核实 {error}"}
    reason = {"done": "历史交付", "ci": "等待必要 CI 通过", "reopened": f"主线 {merged} CI 失败，待核实修复授权"}
    return {"phase": phase, "ci": ci, "release_pending": phase != "done", "reason": reason[phase]}


def _history_wait(error, merged, current):
    waiting = {"phase": "ci", "merge_commit": merged, "ci": None, "release_pending": True,
               "reason": f"最新交付待核实：{error}"}
    if isinstance(error, ValueError):
        waiting.update(historical=True, publish=False, cleanup=None)
    elif current:
        if current["phase"] == "repair" and current.get("intent"):
            waiting["phase"] = "repair"
        previous = current.get("ci") or {}
        if previous.get("state") == "reopen" and previous.get("merge_commit") == merged:
            waiting["ci"] = previous
    return waiting


def refresh_delivery(root, info, path, merged, *, poll=True, current=None):
    try:
        newer = delivery.newer_delivery(root, info["base"], path, merged)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        return _history_wait(error, merged, current)
    if newer:
        return {**newer, "historical": True, "historical_tree": False, "publish": False, "publish_grant": None,
                "cleanup": None, "cleanup_attempts": 0, "intent": None,
                **observe_ci(root, info, newer["merge_commit"], path)}
    if poll:
        return observe_ci(root, info, merged, path)
    return {}


def release(task):
    data = task.data
    return delivery.Release(task.tree, task.ticket.branch, data["base"], task.ticket.path,
                            data["reviewed_commit"], data["head_commit"], task.info["target"])


def publish(task):
    handoff = release(task)
    data = task.data

    def actual():
        return delivery.release_state(task.root, handoff, authorized=data["publish"],
                                      merge_commit=data.get("merge_commit", ""))

    step = actual()
    action = step["state"]
    pending = (data.get("intent") or {}).get("operation")
    if step.get("prompt") and pending in (None, action):
        if action == "integrate" and data["rounds"] >= task.info["max_rounds"]:
            raise ValueError("整合需要重新审查，已达总轮次上限")
        if action == "push":
            task.save(release_pending=True, merge_commit=step["merge_commit"])
        result = task.release_call(action, step["prompt"], handoff.head_commit)
        step = actual()
        if step["state"] == action:
            task.no_progress(action, result)
    if step["state"] == "ci":
        task.finish("ci", merge_commit=step["merge_commit"], release_pending=True)
    elif step["state"] == "push":
        task.finish("publishing", merge_commit=step["merge_commit"], release_pending=True)
    elif step["state"] == "recheck":
        delivery.git(task.tree, "diff", "--exit-code", handoff.head_commit, step["head_commit"],
                     "--", f":(literal){task.ticket.path}")
        task.finish("testing", base=step["base"], candidate=step["head_commit"], check_index=0,
                    review_start=data["rounds"], feedback="", check_failures={})
    else:
        raise ValueError(f"待核实发布阶段 {step['state']}")


def cleanup_after_ci(data):
    if not data.get("cleanup") and data["publish"] and not data.get("historical"):
        return "pending"
    return data.get("cleanup")


def verify_ci(task):
    data = task.data
    merged = data["merge_commit"]
    if data.get("historical") or data.get("cleanup") or data["phase"] == "repair":
        observed = observe_ci(task.root, task.info, merged, task.ticket.path)
        ci = observed["ci"]
        if ci is None:
            task.save(**observed, polled=time.time())
            return
    else:
        ci = delivery.ci_status(task.root, task.info["target"], merged,
                                ticket_path=task.ticket.path, **ci_options(task.config))
    phase = ci_phase(ci)
    if phase == "done":
        task.finish("done", ci=ci, release_pending=False, cleanup=cleanup_after_ci(data))
    elif phase == "reopened" and data["phase"] == "repair":
        task.save(ci=ci)
    elif phase == "reopened":
        action = "retry 在原卡修复" if data["publish"] else "缺少原卡修复授权，请 Claude 核实"
        task.finish("reopened", ci=ci, release_pending=True, polled=time.time(),
                    reason=f"主线 {merged} CI 失败，resume 复查，{action}")
    else:
        task.finish("ci", ci=ci, release_pending=True, polled=time.time(), reason="等待必要 CI 通过")


def reopen(task):
    data = task.data
    merged = data["merge_commit"]
    if not data["publish"]:
        raise ValueError("缺少原卡修复授权")
    if (data.get("intent") or {}).get("operation") != "reopen":
        verify_ci(task)
        if data["phase"] != "repair":
            return
    if data["rounds"] >= task.info["max_rounds"]:
        raise ValueError("CI 修复需要再次审查，已达总轮次上限")
    target = task.info["target"]
    main = delivery.git(task.root, "rev-parse", f"refs/heads/{target}")
    require_current(task.root, target, main)
    delivery.git(task.root, "merge-base", "--is-ancestor", merged, main)
    try:
        evidence = delivery.current_delivery(task.root, main, task.ticket.path)
    except (OSError, subprocess.SubprocessError) as error:
        task.save(polled=time.time(), **_history_wait(error, merged, data))
        return
    if not delivery.same_delivery(evidence, data):
        raise ValueError("原卡交接与主线证据不符")
    if data.get("historical"):
        owned = data.get("historical_tree", False)
        if not owned:
            task.save(intent={"action": "prepare_repair", "sha": data["head_commit"]})
        delivery.prepare_repair(task.root, task.tree, task.ticket.branch, data["head_commit"], owned=owned)
        if not owned:
            task.verify(data["head_commit"])
            task.save(base=delivery.git(task.root, "rev-parse", merged + "^1"), historical_tree=True, intent=None)
    head = delivery.verify_worktree(task.tree, task.ticket.branch, data["head_commit"])
    if head == data["head_commit"] and head != main:
        if not data.get("historical"):
            published = delivery.release_state(task.root, release(task), authorized=True, merge_commit=merged)
            if published["state"] != "ci":
                raise ValueError("原交接提交尚未发布")
        result = task.release_call("reopen", f"确认原卡主线 CI 失败，仅在任务树执行 git merge --ff-only {main}", head)
        if delivery.verify_worktree(task.tree, task.ticket.branch, head) == head:
            task.no_progress("reopen", result)
    elif head != data["head_commit"] and (data.get("intent") or {}).get("operation") != "reopen":
        raise ValueError("重开前任务分支已移动")
    task.verify(main)
    previous = {key: data[key] for key in ("base", "reviewed_commit", "head_commit", "merge_commit", "ci")}
    task.finish("implementation", base=main, start=main, review_start=data["rounds"], historical=False, cleanup=None,
                reopened=[*data.get("reopened", []), previous], merge_commit="", ci=None, cleanup_attempts=0,
                feedback="修复原卡主线 CI 失败 " + json.dumps(data["ci"], ensure_ascii=False), check_failures={})


def cleanup(task):
    merged = task.data["merge_commit"]
    if "cleanup_attempts" not in task.data:
        intents = [failure.get("intent") for failure in task.data.get("failures", [])]
        intents.append(task.data.get("intent"))
        calls = {intent["log"] for intent in intents
                 if intent and intent.get("operation") == "cleanup" and intent.get("sha") == merged}
        if calls:
            task.save(cleanup_attempts=len(calls))

    def actual():
        return delivery.cleanup_state(task.root, release(task), merged,
                                      authorized=task.data["publish"], **ci_options(task.config))

    step = actual()
    if step["state"] == "cleanup":
        if not task.data.get("intent") and task.data.get("cleanup_attempts", 0) > task.config["technicalRetries"]:
            task.finish("done", "清理重试已耗尽，交 Claude 核实", cleanup="manual")
            return
        result = task.release_call("cleanup", step["prompt"], merged)
        step = actual()
        if step["state"] == "cleanup":
            task.no_progress("cleanup", result)
    if step["state"] == "absent":
        task.finish("done", cleanup="absent")
    elif step["state"] in ("pending", "reopen"):
        task.finish(ci_phase(step), ci=step, release_pending=True, polled=time.time(), reason="必要 CI 结论已变化")
    else:
        raise ValueError(f"待核实清理 {step['state']}")
