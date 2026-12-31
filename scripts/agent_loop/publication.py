from functools import partial
import json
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


def verify_ci(task):
    data = task.data
    merged = data["merge_commit"]
    ci = delivery.ci_status(task.root, task.info["target"], merged, **ci_options(task.config))
    if ci["state"] == "done":
        task.finish("done", ci=ci, release_pending=False, cleanup="pending" if data["publish"] else None)
    elif ci["state"] == "reopen":
        if data["phase"] == "reopened" and task.retry and data["publish"]:
            task.finish("repair", ci=ci, release_pending=True)
        else:
            task.finish("reopened", ci=ci, release_pending=True, polled=time.time(),
                        reason=f"主线 {merged} CI 失败，resume 复查，retry 在原卡修复")
    else:
        task.finish("ci", ci=ci, release_pending=True, polled=time.time(), reason="等待必要 CI 通过")


def reopen(task):
    data = task.data
    merged = data["merge_commit"]
    if data["rounds"] >= task.info["max_rounds"]:
        raise ValueError("CI 修复需要再次审查，已达总轮次上限")
    require_current(task.root, task.info["target"], merged)
    head = delivery.verify_worktree(task.tree, task.ticket.branch, data["head_commit"])
    if head == data["head_commit"]:
        published = delivery.release_state(task.root, release(task), authorized=data["publish"], merge_commit=merged)
        if published["state"] != "ci":
            raise ValueError("原交接提交尚未发布")
        result = task.release_call("reopen", f"确认原卡主线 CI 失败，仅在任务树执行 git merge --ff-only {merged}", head)
        if delivery.verify_worktree(task.tree, task.ticket.branch, head) == head:
            task.no_progress("reopen", result)
    elif not data.get("intent"):
        raise ValueError("重开前任务分支已移动")
    task.verify(merged)
    previous = {key: data[key] for key in ("base", "reviewed_commit", "head_commit", "merge_commit", "ci")}
    task.finish("implementation", base=merged, start=merged, review_start=data["rounds"],
                reopened=[*data.get("reopened", []), previous], merge_commit="", ci=None,
                feedback="修复原卡主线 CI 失败 " + json.dumps(data["ci"], ensure_ascii=False), check_failures={})


def cleanup(task):
    merged = task.data["merge_commit"]

    def actual():
        return delivery.cleanup_state(task.root, release(task), merged,
                                      authorized=task.data["publish"], **ci_options(task.config))

    step = actual()
    if step["state"] == "cleanup":
        result = task.release_call("cleanup", step["prompt"], merged)
        step = actual()
        if step["state"] == "cleanup":
            task.no_progress("cleanup", result)
    if step["state"] == "absent":
        task.finish("done", cleanup="absent")
    elif step["state"] in ("pending", "reopen"):
        phase = "ci" if step["state"] == "pending" else "reopened"
        task.finish(phase, ci=step, release_pending=True, polled=time.time(), reason="必要 CI 结论已变化")
    else:
        raise ValueError(f"待核实清理 {step['state']}")
