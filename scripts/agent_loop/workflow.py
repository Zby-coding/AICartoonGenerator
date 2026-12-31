from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import json
from pathlib import Path
import posixpath
import re
import subprocess
import sys
import time
from uuid import uuid4

from . import commands, delivery, publication, review
from .delivery import git
from .state import Store
from .tickets import Ticket, ordered


class TechnicalFailure(Exception):
    pass


class BudgetReached(Exception):
    pass


def model_options(ticket, role, config):
    models = config.get("models", {})
    defaults = models.get("default", {})
    preferences = models.get(role, {})
    model = ticket.model or preferences.get("model") or defaults.get("model")
    effort = ticket.effort or preferences.get("effort") or defaults.get("effort")
    options = []
    if model:
        if model not in config.get("allowedModels", []) or model.startswith("-"):
            raise ValueError(f"未授权的模型 {model}")
        options.extend(["--model", model])
    if effort:
        if effort.startswith("-"):
            raise ValueError(f"无效推理强度 {effort}")
        if role == "implementation":
            options.extend(["-c", "model_reasoning_effort=" + json.dumps(effort)])
        else:
            options.extend(["--effort", effort])
    return options


def reported_commit(report, branch):
    text = report.replace("`", "").replace("**", "")

    def fields(label):
        return re.findall(
            rf"(?im)^[ \t]*(?:[-*][ \t]+)?(?:{label})"
            r"(?:[ \t]*[:：为][ \t]*|[ \t]+)([^\r\n]*?)[ \t]*\r?$", text
        )

    if fields(r"(?:task )?branch|(?:任务|实现)?分支") != [branch]:
        raise ValueError(f"本轮报告必须唯一指明任务分支 {branch}")
    commits = fields(r"(?:(?:implementation|fix) )?commit|(?:本轮)?(?:实现|返工|修复)?提交")
    if len(commits) != 1 or not re.fullmatch(r"[a-fA-F0-9]{40}", commits[0]):
        raise ValueError("本轮报告必须唯一指明 40 位实现提交 SHA")
    return commits[0].lower()


class Task:
    def __init__(self, root: Path, store: Store, batch: dict, ticket: Ticket):
        self.root = root
        self.store = store
        self.batch = batch["id"]
        self.info = batch["info"]
        self.config = self.info["config"]
        self.ticket = ticket
        self.data = batch["tasks"][ticket.path]
        self.tree = Path(self.data["worktree"])
        self.previous = None

    def save(self, **changes):
        self.store.save(self.batch, self.ticket.path, **changes)
        self.data.update(changes)

    def finish(self, phase, reason="", **changes):
        changes.setdefault("error", None)
        self.save(phase=phase, intent=None, reason=reason, retries=0, next_retry=None, since=time.time(), **changes)

    def failure(self, error):
        phase = self.data["phase"]
        attempt = self.data.get("retries", 0) + 1
        if phase == "done":
            attempt = max(attempt, self.data.get("cleanup_attempts", 0))
        exhausted = attempt > self.config.get("technicalRetries", 3)
        delay = self.config.get("retryDelay", 1) * 2 ** (attempt - 1)
        retry_at = None if exhausted else time.time() + delay
        record = {"phase": phase, "attempt": attempt, "reason": str(error),
                  "next_retry": retry_at, "intent": self.data.get("intent")}
        print(f"{self.ticket.path} {phase} 尝试 {attempt} {error}", file=sys.stderr, flush=True)
        cleanup = exhausted and phase == "done"
        reason = f"清理重试已耗尽，交 Claude 核实：{error}" if cleanup else str(error)
        self.save(phase="failed" if exhausted and phase != "done" else phase, checkpoint=phase, retries=attempt,
                  reason=reason, error=str(error) if exhausted else None, intent=None,
                  next_retry=retry_at, failures=[*self.data.get("failures", []), record],
                  **({"cleanup": "manual"} if cleanup else {}))

    def verify(self, expected):
        if delivery.verify_worktree(self.tree, self.ticket.branch, expected) != expected:
            raise ValueError(f"任务分支偏离固定提交 {expected}")

    def recover_call(self, intent):
        log = Path(intent["log"])
        if commands.active(log):
            raise commands.UnsafeProcessError(f"命令仍在运行 {log}")
        metadata = Path(f"{log}.json")
        if not metadata.exists():
            return
        record = json.loads(metadata.read_text("utf-8"))
        if any(record[key] != intent[key] for key in ("sha", "cwd", "argv")):
            raise ValueError(f"命令记录与检查点冲突 {log}")
        role = intent["action"]
        stdout = Path(f"{log}.stdout.log")
        body = stdout.read_text("utf-8", errors="replace") if record.get("finished_at") or stdout.exists() else ""
        usage = record.get("usage") or commands.usage_from_stdout(body)
        if role != "test":
            self.store.record(self.batch, self.ticket.path, log.name, role, usage, record.get("seconds", 0))
        if record.get("finished_at"):
            self.previous = commands.Result(
                record["code"], body,
                Path(f"{log}.stderr.log").read_text("utf-8", errors="replace"),
                record["seconds"], usage, record["timed_out"],
            )

    def call(self, role, argv, sha, prompt="", *, cwd=None, operation=None):
        cwd = cwd or self.tree
        intent = self.data.get("intent") or {}
        if intent.get("log"):
            if (role, argv, sha, str(cwd)) != (intent["action"], intent["argv"], intent["sha"], intent["cwd"]):
                raise ValueError("待恢复命令或固定提交已变化")
            if self.previous is None:
                raise TechnicalFailure(f"调用中断 {intent['log']}")
            return self.previous
        if role != "test" and self.store.budget_reached(self.batch, self.ticket.path, self.config.get("budget", {})):
            raise BudgetReached("已达任务或批次预算，暂停新模型调用")
        log = Path(self.data["logs"]) / f"{role}-{uuid4().hex}"
        gate = self.data["release_pending"] or operation in ("merge", "push")
        changes = {}
        if operation == "cleanup":
            changes["cleanup_attempts"] = self.data.get("cleanup_attempts", 0) + 1
        self.save(intent={"action": role, "log": str(log), "sha": sha, "argv": argv,
                          "cwd": str(cwd), "operation": operation}, release_pending=gate, **changes)
        timeout = self.config.get("timeouts", {}).get(self.data["stage"], 1800)
        result = commands.execute(argv, cwd, input_text=prompt, log=log, timeout=timeout, sha=sha)
        if role != "test":
            self.store.record(self.batch, self.ticket.path, log.name, role, result.usage, result.seconds)
        return result

    def summary(self):
        return (f"Ticket: {self.ticket.path}\nBranch: {self.ticket.branch}\n"
                f"Base commit: {self.data['base']}\nWorktree: {self.tree}\n")

    def release_call(self, action, instructions, sha):
        if not self.data["publish"]:
            raise ValueError("等待发布授权")
        prefix = self.config.get("commands", {}).get("claude", ["claude"])
        argv = [*prefix, "-p", "--output-format", "json", *model_options(self.ticket, "release", self.config)]
        prompt = self.summary() + f"Action: {action}\n本批次仅授权以下动作。\n{instructions}"
        cwd = self.tree if action in ("integrate", "reopen") else self.root
        return self.call("release", argv, sha, prompt, cwd=cwd, operation=action)

    def no_progress(self, action, result):
        raise TechnicalFailure(f"{action} 未生效 (exit {result.code}) {result.stderr or result.stdout}")

    def prepare(self):
        recovering = self.data.get("intent")
        if not recovering:
            base = git(self.root, "rev-parse", f"refs/heads/{self.info['target']}")
            if self.data["publish"]:
                publication.require_current(self.root, self.info["target"], base)
            git(self.root, "merge-base", "--is-ancestor", self.info["base"], base)
            git(self.root, "diff", "--exit-code", self.info["base"], base, "--", f":(literal){self.ticket.path}")
            self.save(base=base, intent={"action": "prepare", "sha": base})
        base = self.data["base"]
        if not recovering or not self.tree.exists():
            delivery.prepare(self.root, self.tree, self.ticket.branch, base)
        self.verify(base)
        self.finish("implementation", start=base)

    def implement(self):
        start = self.data["start"]
        head = delivery.verify_worktree(self.tree, self.ticket.branch, start)
        if head != start:
            if not self.data.get("intent"):
                raise ValueError("实现前任务分支已移动")
            self.accept_implementation(start, head)
            return
        prompt = self.summary() + (
            "按 AGENTS.md 和 docs/agents/collaboration.md 阅读原卡和规格，先复现再实施本卡。"
            "只在分配的工作树提交代码、测试和文档，禁止合并、推送或修改其他分支。"
            "关联工作树的 Git 元数据可能只读，仅为本卡 git add -- 精确文件和 git commit -m 请求审批。"
            "审批不可用或被拒绝时立即停止，保留现场和原因。"
            "只运行无需额外资源的检查，禁止自行运行需要额外资源的检查，交控制器独立调度。"
            "在原卡 ## Comments 下仅追加并提交一份 ## Implementation Report，"
            "报告必须单独提交且仅追加原卡，用 Branch: 和 Commit: 分行标明任务分支和父提交的 40 位实现 SHA，"
            "列明变更文件、命令和结果、风险，"
            "以及最小实现、文档、音视频三行证据。"
            "完成后保持工作树干净。"
        )
        if self.data.get("feedback"):
            prompt += f"\n仅处理下列待修问题：\n{self.data['feedback']}\n"
        if self.data.get("report_only"):
            prompt = (self.summary() + f"已有实现提交 {start}。仅补本轮 ## Implementation Report。"
                      "按 docs/agents/collaboration.md 补齐证据，Branch: 和 Commit: 各独占一行，写完整实现 SHA。"
                      "仅向原卡 ## Comments 追加并提交报告。"
                      "只为本卡 git add -- 和 git commit -m 请求审批，保留其他文件和分支。")
        prefix = self.config.get("commands", {}).get("codex", ["codex"])
        options = model_options(self.ticket, "implementation", self.config)
        argv = [*prefix, "exec", "--json", "--approve-for-me", *options, "-"]
        result = self.call("codex", argv, start, prompt)
        if result.code and any(word in result.stderr.lower() for word in ("--approve-for-me", "approval", "permission denied")):
            raise ValueError(f"请核实 Codex 审批环境 {result.stderr}")
        head = delivery.verify_worktree(self.tree, self.ticket.branch, start)
        if head == start and (result.code or result.timed_out):
            raise TechnicalFailure(f"Codex exit {result.code}: {result.stderr}")
        self.accept_implementation(start, head)

    def accept_implementation(self, start, head):
        if head == start:
            raise ValueError("缺少本轮实现提交")
        previous, current = [
            subprocess.check_output(["git", "cat-file", "blob", f"{sha}:{self.ticket.path}"],
                                    cwd=self.tree).decode("utf-8") for sha in (start, head)
        ]
        if previous == current and not self.data.get("report_only"):
            self.finish("implementation", start=head, report_only=True)
            return
        review.verify_report(previous, current)
        report = current[len(previous):]
        revision = reported_commit(report, self.ticket.branch)
        wrong_round = revision != start if self.data.get("report_only") else revision == start
        if wrong_round or git(self.tree, "show", "-s", "--format=%P", head) != revision:
            raise ValueError(f"报告唯一父提交必须是本轮实现 {revision}")
        try:
            appended = delivery.ticket_append(self.tree, self.ticket.path, revision, head, report=True)
        except ValueError as error:
            raise ValueError(f"报告提交只能追加原卡：{error}") from error
        if not current.startswith(previous) or appended != report.encode("utf-8"):
            raise ValueError("报告提交前原卡已变化")
        self.finish("testing", candidate=head, check_index=0, report_only=False)

    def test(self):
        head = self.data["candidate"]
        self.verify(head)
        index = self.data["check_index"]
        argv = self.ticket.checks[index]
        result = self.call("test", argv, head)
        evidence = {**self.data["intent"], "index": index, "code": result.code, "seconds": result.seconds,
                    "timed_out": result.timed_out}
        checks = [*self.data["checks"], evidence]
        self.verify(head)
        if result.code == 127 and not result.timed_out:
            self.finish("environment", f"等待检查命令 {argv} {result.stderr}", checks=checks, checkpoint="testing")
            return
        if result.timed_out:
            raise TechnicalFailure(f"检查超时 {argv} {result.stderr}")
        if result.code:
            feedback = f"检查失败 {argv} (exit {result.code})\n{(result.stdout + result.stderr)[-3000:]}"
            attempts = self.data.get("check_failures", {})
            key = str(index)
            attempts[key] = attempts.get(key, 0) + 1
            if attempts[key] >= 3:
                self.finish("failed", checks=checks, error=f"同一检查连续修复无进展，交 Claude 判断\n{feedback}")
            else:
                self.finish("implementation", start=head, feedback=feedback, checks=checks,
                            check_failures=attempts)
            return
        phase = "review" if index + 1 == len(self.ticket.checks) else "testing"
        self.finish(phase, check_index=index + 1, checks=checks)

    def review(self):
        head = self.data["candidate"]
        self.verify(head)
        latest = {item["index"]: item for item in self.data["checks"] if item["sha"] == head}
        checks = [latest[index] for index in sorted(latest)]
        passed = [item["argv"] for item in checks if not item["code"] and not item["timed_out"]]
        if not passed or passed != self.ticket.checks:
            raise ValueError("候选提交缺少完整的独立检查证据")
        offset = self.data.get("review_start", 0)
        history = self.data["history"][offset:]
        prompt = (self.summary() + f"Reviewed commit: {head}\nChecks: {json.dumps(checks, ensure_ascii=False)}\n"
                  f"git diff {self.data['base']}...{head}\n" + review.REVIEW_INSTRUCTIONS
                  + "\n本次在独立上下文执行 Scope: FULL。")
        if history:
            prompt += (f"\n核对增量 git diff {self.data['reviewed_commit']}..{head}，逐项复验上轮问题：\n"
                       + history[-1]["blocking"])
        prefix = self.config.get("commands", {}).get("claude", ["claude"])
        options = model_options(self.ticket, "review", self.config)
        argv = [*prefix, "-p", "--output-format", "json", "--permission-mode", "plan", *options]
        result = self.call("claude", argv, head, prompt)
        self.verify(head)
        if result.code or result.timed_out:
            raise TechnicalFailure(f"Claude exit {result.code}: {result.stderr}")
        try:
            decision = review.parse_review(commands.claude_text(result))
            outcome = review.advance(history, decision, self.info["max_rounds"] - offset)
            if decision["verified"]:
                commits = git(self.tree, "rev-list", "--first-parent", f"{self.data['head_commit']}..{head}")
                for verification in decision["verified"].values():
                    fix = verification["commit"].lower()
                    if sum(commit.startswith(fix) for commit in commits.splitlines()) != 1:
                        raise ValueError(f"修复提交不属于本轮或不唯一 {fix}")
        except ValueError as error:
            raise TechnicalFailure(str(error)) from error
        self.finish("handoff", reviewed_commit=head, history=[*self.data["history"], decision], outcome=outcome,
                    rounds=self.data["rounds"] + 1, verdict=decision["verdict"])

    def handoff(self):
        reviewed = self.data["reviewed_commit"]
        if self.data["candidate"] != reviewed:
            raise ValueError("交接提交与已审提交不匹配")
        if git(self.tree, "branch", "--show-current") != self.ticket.branch:
            raise ValueError("交接前任务分支已变化")
        self.save(intent={"action": "handoff", "sha": reviewed})
        head = delivery.record_review(self.tree, self.ticket.path, reviewed,
                                      self.data["rounds"], self.data["history"][-1])
        if self.data["outcome"] == "rework":
            self.finish("implementation", head_commit=head, start=head, feedback=self.data["history"][-1]["blocking"])
        elif self.data["outcome"] == "escalate":
            self.finish("failed", head_commit=head, error="审查达到上限或连续无进展，交 Claude 判断")
        else:
            reason = "等待主线发布" if self.data["publish"] else "已批准，等待发布授权"
            self.finish("approved", reason, head_commit=head)

    def run(self, operation):
        safe = True
        try:
            if self.tree.exists() and not self.data.get("historical"):
                common = git(self.tree, "rev-parse", "--path-format=absolute", "--git-common-dir")
                if Path(common).resolve().parent != Path(self.info["root"]):
                    raise ValueError(f"任务工作树属于其他仓库 {self.tree}")
            intent = self.data.get("intent") or {}
            if intent.get("log"):
                self.recover_call(intent)
            operation(self)
        except commands.UnsafeProcessError as error:
            safe = False
            self.save(reason=str(error))
        except BudgetReached as error:
            if self.data["phase"] == "done":
                self.save(cleanup="budget", reason=str(error))
            else:
                self.save(phase="budget", checkpoint=self.data["phase"], reason=str(error))
            print(f"{self.ticket.path} {error}", file=sys.stderr)
        except TechnicalFailure as error:
            self.failure(error)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
            detail = (error.stderr or b"").decode("utf-8", errors="replace")
            problem = f"{error} {detail}".strip()
            if "ls-remote" in error.cmd or "api" in error.cmd:
                self.failure(problem)
            else:
                self.stop(problem)
        except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
            self.stop(str(error))
        finally:
            if safe:
                self.store.release(self.batch, self.ticket.path)
                detail = self.data.get("error") or self.data.get("reason") or self.data["phase"]
                print(f"{self.ticket.path} {detail}", file=sys.stderr, flush=True)

    def stop(self, reason):
        if self.data["phase"] == "repair" and self.data.get("historical"):
            self.save(phase="manual", reason=f"历史修复交 Claude 核实：{reason}", release_pending=True)
        elif self.data["phase"] == "done":
            self.save(cleanup="failed", reason=reason, polled=time.time())
        else:
            self.save(phase="failed", checkpoint=self.data["phase"], error=reason)


STAGES = {
    "waiting": ("implementation", Task.prepare),
    "ready": ("implementation", Task.prepare),
    "implementation": ("implementation", Task.implement),
    "testing": ("test", Task.test),
    "review": ("review", Task.review),
    "handoff": ("handoff", Task.handoff),
    "approved": ("release", publication.publish),
    "publishing": ("release", publication.publish),
    "ci": ("ci", publication.verify_ci),
    "reopened": ("ci", publication.verify_ci),
    "repair": ("release", publication.reopen),
    "done": ("release", publication.cleanup),
}


def resources(ticket, stage):
    if stage == "implementation":
        files = ["file:" + posixpath.normpath(name.replace("\\", "/")).casefold() for name in ticket.files]
        return files + [name for name in ticket.resources if name.partition(":")[0].casefold() != "gpu"]
    if stage == "test":
        return ticket.resources
    return []


def recover_owners(store, batch):
    for path, task in batch["tasks"].items():
        if not task["owner"]:
            continue
        log = (task.get("intent") or {}).get("log")
        try:
            if log and commands.active(Path(log)):
                continue
            store.recover(batch["id"], path)
        except RuntimeError as error:
            print(error, file=sys.stderr)


def retry_checkpoints(store, saved):
    paths = set()
    for path, data in saved["tasks"].items():
        if data["owner"] or data.get("retries", 0) > saved["info"]["config"]["technicalRetries"]:
            continue
        if data["phase"] == "failed":
            checkpoint = data.get("checkpoint")
            if checkpoint not in ("approved", "publishing", "ci", "repair", "handoff"):
                continue
            store.save(saved["id"], path, phase=checkpoint, error=None)
        elif data["phase"] != "reopened" and not (data["phase"] == "done" and data.get("cleanup") == "failed"):
            continue
        paths.add(path)
    return paths


def drive(root, store, batch_id, tickets, *, retry_paths=None, external=(), initial=False):
    started = time.time()
    saved = store.read(batch_id)
    if any(task["owner"] for task in saved["tasks"].values()):
        recover_owners(store, saved)
        saved = store.read(batch_id)
    repairable = {path for path in retry_paths or () if saved["tasks"][path]["phase"] == "reopened"}
    if not initial:
        for ticket in tickets.values():
            data = saved["tasks"].get(ticket.path)
            if not data or data["owner"] or data["phase"] == "manual" or not (data.get("intent") or {}).get("log"):
                continue
            task = Task(root, store, saved, ticket)
            try:
                task.recover_call(data["intent"])
            except (commands.UnsafeProcessError, ValueError, KeyError, TypeError, OSError) as error:
                task.save(phase="manual", checkpoint=data["phase"], reason=f"命令恢复交 Claude 核实：{error}")
        info = saved["info"]
        latest = git(root, "rev-parse", f"refs/heads/{info['target']}")
        for path, data in saved["tasks"].items():
            if data["owner"] or data["phase"] not in ("done", "ci", "reopened", "repair"):
                continue
            repair_intent = data.get("intent") if data["phase"] == "repair" else None
            repair = data["phase"] == "repair" and not repair_intent
            observed = publication.refresh_delivery(root, {**info, "base": latest}, path, data["merge_commit"],
                                                    poll=data["phase"] == "done" or repair, repair_intent=repair_intent)
            if repair and not observed.get("historical"):
                if observed["phase"] == "reopened":
                    repairable.add(path)
                elif observed["phase"] == "done":
                    observed["cleanup"] = publication.cleanup_after_ci(data)
            if repair or observed.get("release_pending") or observed.get("historical"):
                store.save(batch_id, path, polled=time.time() if observed["release_pending"] else 0, **observed)
            elif observed and data.get("ci") != observed["ci"]:
                store.save(batch_id, path, ci=observed["ci"])
    external = {number for number in external if number in tickets and tickets[number].path not in saved["tasks"]}

    def completed_tasks(batch):
        done = {path for path, task in batch["tasks"].items() if task["phase"] == "done" and not task["owner"]}
        return external | {number for number, ticket in tickets.items() if ticket.path in done}

    already_done = completed_tasks(saved)
    running = {}
    with ThreadPoolExecutor() as pool:
        while True:
            batch = store.read(batch_id)
            if batch["control"] != "run":
                break
            candidates = {}
            deliveries = []
            repairs = []
            completed = completed_tasks(batch)
            delays = []
            now = time.time()
            for number, ticket in tickets.items():
                data = batch["tasks"].get(ticket.path)
                if not data or data["owner"] or number in running:
                    continue
                if initial and data.get("historical"):
                    continue
                if retry_paths is not None and ticket.path not in retry_paths:
                    if data["phase"] != "waiting" or ticket.satisfied(already_done) or not ticket.satisfied(completed):
                        continue
                    retry_paths.add(ticket.path)
                if data["phase"] == "done":
                    if data.get("cleanup") != "pending" and not (retry_paths is not None and data.get("cleanup") == "failed"):
                        continue
                if data["phase"] == "approved" and not data["publish"]:
                    continue
                if data.get("polled", 0) >= started:
                    if (data["phase"] == "reopened" and data["publish"] and ticket.path in repairable
                            and ticket.satisfied(completed)):
                        repairs.append(number)
                    continue
                if data["phase"] not in STAGES:
                    continue
                if (data.get("next_retry") or 0) > now:
                    delays.append(data["next_retry"] - now)
                    continue
                if data["phase"] == "done" or data.get("historical") or (ticket.status == "done" and data.get("reopened")):
                    deliveries.append(number)
                else:
                    candidates[number] = (bool(data.get("feedback")), now - data.get("since", now))
            limits = batch["info"]["config"]["concurrency"]
            stages = deliveries + ordered(tickets, completed, candidates)
            if not running and not any(batch["tasks"][tickets[number].path]["phase"] in ("ci", "reopened")
                                       for number in stages):
                stages.extend(sorted(repairs))
            for number in stages:
                ticket = tickets[number]
                phase = batch["tasks"][ticket.path]["phase"]
                stage, operation = STAGES["repair" if number in repairs else phase]
                if not store.claim(batch_id, ticket.path, stage, resources(ticket, stage), limits.get(stage, 1)):
                    continue
                claimed = store.read(batch_id)
                if claimed["tasks"][ticket.path]["phase"] != phase:
                    store.release(batch_id, ticket.path)
                    continue
                task = Task(root, store, claimed, ticket)
                if number in repairs:
                    repairable.remove(ticket.path)
                    task.save(phase="repair", polled=0, reason="")
                print(f"{batch_id} {ticket.path} {phase} round={task.data.get('rounds', 0)} "
                      f"pid={task.data['pid']} resources={task.data['resources']} elapsed={time.time()-started:.1f}s",
                      file=sys.stderr, flush=True)
                running[number] = pool.submit(task.run, operation)
            if running:
                done, _ = wait(running.values(), timeout=min(delays, default=None), return_when=FIRST_COMPLETED)
                for number, future in list(running.items()):
                    if future in done:
                        future.result()
                        del running[number]
            elif delays:
                time.sleep(min(0.5, *delays))
            else:
                break
    for future in running.values():
        future.result()
    report = store.report(batch_id)
    print(report["progress"], store.directory / batch_id / "report.md", file=sys.stderr)
    return report
