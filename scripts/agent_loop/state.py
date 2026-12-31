from collections import defaultdict
from contextlib import closing, contextmanager
from decimal import Decimal
import json
import os
from pathlib import Path
import socket
import sqlite3
import time
from uuid import uuid4


_METRICS = ("input_tokens", "output_tokens", "cached_input_tokens", "cost_usd")
_COMPLETED = ("done", "completed")
_FAILED = ("failed", "error")


def _cost(calls: list[sqlite3.Row]) -> Decimal:
    return sum((Decimal(str(call["cost_usd"] or 0)) for call in calls), Decimal(0))


def validate_budget(limits: dict) -> None:
    if not isinstance(limits, dict):
        raise ValueError("budget 必须是 JSON 对象")
    for key, value in limits.items():
        if key not in ("task_tokens", "batch_tokens", "task_usd", "batch_usd"):
            raise ValueError(f"未知预算 {key}")
        if type(value) is int and value >= 0:
            continue
        if key.endswith("_usd") and type(value) is float and 0 <= value < float("inf"):
            continue
        raise ValueError(f"无效预算 {key}")


def _reached(calls: list[sqlite3.Row], path: str, limits: dict) -> set[str]:
    reached = set()
    task_calls = [call for call in calls if call["path"] == path]
    for scope, rows in (("task", task_calls), ("batch", calls)):
        tokens = f"{scope}_tokens"
        usd = f"{scope}_usd"
        used = sum((row["input_tokens"] or 0) + (row["output_tokens"] or 0) for row in rows)
        if tokens in limits and used >= limits[tokens]:
            reached.add(tokens)
        if usd in limits and _cost(rows) >= Decimal(str(limits[usd])):
            reached.add(usd)
    return reached


def _totals(calls: list[sqlite3.Row]) -> dict:
    totals = {"calls": len(calls), "seconds": sum(call["seconds"] for call in calls)}
    for key in _METRICS:
        values = [call[key] for call in calls]
        if not values or None in values:
            totals[key] = None
        elif key == "cost_usd":
            totals[key] = float(_cost(calls))
        else:
            totals[key] = sum(values)
    return totals


def _usage(calls: list[sqlite3.Row]) -> dict:
    roles = defaultdict(list)
    for call in calls:
        roles[call["role"]].append(call)
    return {**_totals(calls), "roles": {role: _totals(rows) for role, rows in roles.items()}}


def _add_time(timings: dict, stage: str, seconds: float | None) -> None:
    previous = timings.get(stage, 0)
    timings[stage] = None if previous is None or seconds is None else previous + seconds


def _summarize(tasks: dict) -> dict:
    progress = {"total": len(tasks), "completed": 0, "running": 0, "waiting": 0, "failed": 0}
    reworks = []
    timings = {}
    for task in tasks.values():
        for stage, seconds in task["stage_seconds"].items():
            _add_time(timings, stage, seconds)
        if task["owner"]:
            progress["running"] += 1
        elif task["phase"] in _COMPLETED:
            progress["completed"] += 1
        elif task["phase"] in _FAILED:
            progress["failed"] += 1
        else:
            progress["waiting"] += 1
        rounds = task.get("rounds", 0)
        verdict = task.get("verdict")
        if rounds and verdict in ("APPROVED", "CHANGES_REQUESTED"):
            reworks.append(rounds - 1 if verdict == "APPROVED" else rounds)
    review = {
        "reviewed": len(reworks),
        "first_pass_rate": reworks.count(0) / len(reworks) if reworks else None,
        "average_reworks": sum(reworks) / len(reworks) if reworks else None,
    }
    return {"progress": progress, "review": review, "stage_seconds": timings}


def _single_result(report: dict) -> dict:
    path, task = next(iter(report["tasks"].items()))
    fields = ("branch", "worktree", "logs", "verdict", "reviewed_commit", "head_commit", "error")
    status = "running"
    if task["phase"] in _FAILED:
        status = "failed"
    elif task["phase"] == "approved" or task["phase"] in _COMPLETED:
        status = "approved"
    return {
        "ticket": path,
        "status": status,
        "base_ref": report["info"].get("target"),
        "base_commit": task.get("base", report["info"].get("base")),
        "rounds": task.get("rounds", 0),
        **{key: task.get(key) for key in fields},
    }


def _usage_lines(record: dict) -> list[str]:
    usage = record["usage"]
    lines = []
    for stage, seconds in record["stage_seconds"].items():
        duration = "未知" if seconds is None else f"{seconds:.2f} 秒"
        lines.append(f"- {stage} 耗时 {duration}")
    for name, stats in [("合计", usage), *usage["roles"].items()]:
        incoming, outgoing, cached, cost = (
            stats[key] if stats[key] is not None else "未知" for key in _METRICS
        )
        lines.append(
            f"- {name} 调用 {stats['calls']} 次，耗时 {stats['seconds']:.2f} 秒，"
            f"输入 {incoming}，输出 {outgoing}，缓存 {cached}，费用（USD）{cost}"
        )
    return lines


def _markdown(report: dict) -> str:
    progress = report["progress"]
    review = report["review"]
    rate = f"{review['first_pass_rate']:.0%}" if review["reviewed"] else "未知"
    average = f"{review['average_reworks']:.2g}" if review["reviewed"] else "未知"
    lines = [
        f"# 需求批次 {report['id']}（{report['control']}）", "",
        f"- 共 {progress['total']}，已完成 {progress['completed']}，执行中 {progress['running']}，"
        f"等待 {progress['waiting']}，异常 {progress['failed']}",
        f"- 首轮通过率 {rate}，平均返工 {average} 次",
        *_usage_lines(report),
    ]
    for path, task in report["tasks"].items():
        lines.extend(["", f"## {path}", "", f"- 阶段 {task['phase']}，审查 {task.get('rounds', 0)} 轮"])
        if task["owner"]:
            resources = ", ".join(task["resources"])
            lines.append(f"- {task['stage']} · {task['node']} PID {task['pid']} · {resources}")
        if task["release_pending"]:
            lines.append("- 等待主线 CI 通过，暂停其他任务发布")
        for field in ("reviewed_commit", "head_commit", "merge_commit", "ci", "logs", "reason", "error"):
            if task.get(field):
                lines.append(f"- {field} {task[field]}")
        lines.extend(_usage_lines(task))
    return "\n".join(lines) + "\n"


def _checkpoint(row: sqlite3.Row, *, interrupted=False) -> dict:
    task = json.loads(row["data"])
    timings = task.setdefault("stage_seconds", {})
    if row["holder"]:
        holder = json.loads(row["holder"])
        elapsed = None if interrupted else max(0, time.time() - holder["claimed_at"])
        _add_time(timings, holder["stage"], elapsed)
    return task


def _task(row: sqlite3.Row) -> dict:
    holder = json.loads(row["holder"]) if row["holder"] else {"owner": None}
    return {**_checkpoint(row), "release_pending": bool(row["release_pending"]), **holder}


def _mainline(batch: sqlite3.Row) -> tuple:
    info = json.loads(batch["info"])
    return info.get("root"), info.get("target", "master")


def _owner_exited(holder: dict) -> bool:
    pid = holder.get("pid")
    if not holder.get("owner") or holder.get("node") != socket.gethostname():
        return False
    if type(pid) is not int or pid <= 0:
        return False
    if os.name == "nt":
        import _winapi

        try:
            handle = _winapi.OpenProcess(_winapi.SYNCHRONIZE, False, pid)
        except OSError as error:
            return error.winerror == 87
        try:
            return _winapi.WaitForSingleObject(handle, 0) == _winapi.WAIT_OBJECT_0
        finally:
            _winapi.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except OSError:
        return False
    return False


class Store:
    def __init__(self, directory: Path, readonly: bool = False):
        self.directory = directory.resolve()
        self.database = self.directory / "state.sqlite3"
        self.readonly = readonly
        self.owner = uuid4().hex
        if readonly:
            return
        self.directory.mkdir(parents=True, exist_ok=True)
        with self._transaction(write=True) as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS batches (
                    id TEXT PRIMARY KEY, info TEXT NOT NULL, control TEXT NOT NULL DEFAULT 'run'
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS tasks (
                    batch_id TEXT REFERENCES batches(id), path TEXT, data TEXT NOT NULL,
                    holder TEXT, claimed REAL, release_pending INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (batch_id, path)
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS calls (
                    batch_id TEXT, path TEXT, call_id TEXT, role TEXT NOT NULL, seconds REAL NOT NULL,
                    input_tokens INTEGER, output_tokens INTEGER,
                    cached_input_tokens INTEGER, cost_usd REAL,
                    PRIMARY KEY (batch_id, path, call_id),
                    FOREIGN KEY (batch_id, path) REFERENCES tasks(batch_id, path)
                )
            """)
            db.execute("CREATE INDEX IF NOT EXISTS task_history ON tasks(path, claimed DESC)")

    @contextmanager
    def _transaction(self, *, write=False):
        if self.readonly and write:
            raise PermissionError("Read-only task store")
        mode = "rwc" if write else "ro"
        uri = f"{self.database.as_uri()}?mode={mode}"
        with closing(sqlite3.connect(uri, uri=True, timeout=15)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db

    def create(self, batch_id: str, info: dict, tasks: dict[str, dict]) -> None:
        with self._transaction(write=True) as db:
            db.execute("INSERT INTO batches(id, info) VALUES (?, ?)", (batch_id, json.dumps(info)))
            for path, initial in tasks.items():
                task = initial.copy()
                pending = task.pop("release_pending", False)
                db.execute(
                    "INSERT INTO tasks(batch_id, path, data, release_pending) VALUES (?, ?, ?, ?)",
                    (batch_id, path, json.dumps(task), pending),
                )

    def latest(self) -> str:
        if not self.database.exists():
            return ""
        with self._transaction() as db:
            row = db.execute("SELECT id FROM batches ORDER BY rowid DESC LIMIT 1").fetchone()
            return row["id"] if row else ""

    def _prior(self, db: sqlite3.Connection, path: str) -> sqlite3.Row | None:
        return db.execute(
            """SELECT * FROM tasks WHERE path = ?
               ORDER BY holder IS NOT NULL DESC, release_pending DESC, claimed DESC, rowid DESC LIMIT 1""",
            (path,),
        ).fetchone()

    def prior(self, path: str) -> dict | None:
        if not self.database.exists():
            return None
        with self._transaction() as db:
            row = self._prior(db, path)
            return {**_task(row), "batch_id": row["batch_id"]} if row else None

    def read(self, batch_id: str) -> dict:
        with self._transaction() as db:
            return self._read(db, batch_id)

    def _read(self, db: sqlite3.Connection, batch_id: str) -> dict:
        batch = db.execute("SELECT * FROM batches WHERE id = ?", (batch_id,)).fetchone()
        if not batch:
            raise KeyError(batch_id)
        rows = db.execute("SELECT * FROM tasks WHERE batch_id = ?", (batch_id,))
        return {
            "id": batch_id,
            "info": json.loads(batch["info"]),
            "control": batch["control"],
            "tasks": {row["path"]: _task(row) for row in rows},
        }

    def control(self, batch_id: str, action: str) -> None:
        if action not in ("run", "pause", "stop"):
            raise ValueError(f"Invalid control action: {action}")
        with self._transaction(write=True) as db:
            result = db.execute("UPDATE batches SET control = ? WHERE id = ?", (action, batch_id))
            if not result.rowcount:
                raise KeyError(batch_id)

    def _owned(self, db: sqlite3.Connection, batch_id: str, path: str, *, recover=False) -> sqlite3.Row:
        row = db.execute(
            "SELECT * FROM tasks WHERE batch_id = ? AND path = ?", (batch_id, path)
        ).fetchone()
        if not row:
            raise KeyError((batch_id, path))
        if row["holder"]:
            holder = json.loads(row["holder"])
            if recover:
                if not _owner_exited(holder):
                    raise RuntimeError(f"Cannot verify that the owner exited: {path}")
            elif holder["owner"] != self.owner or holder["pid"] != os.getpid():
                raise RuntimeError(f"Task held by another worker: {path}")
        return row

    def save(self, batch_id: str, path: str, **changes) -> None:
        with self._transaction(write=True) as db:
            row = self._owned(db, batch_id, path)
            task = json.loads(row["data"])
            pending = changes.pop("release_pending", row["release_pending"])
            task.update(changes)
            db.execute(
                "UPDATE tasks SET data = ?, release_pending = ? WHERE batch_id = ? AND path = ?",
                (json.dumps(task), pending, batch_id, path),
            )

    def claim(self, batch_id: str, path: str, stage: str, resources: list[str], limit: int) -> bool:
        with self._transaction(write=True) as db:
            batch = db.execute("SELECT * FROM batches WHERE id = ?", (batch_id,)).fetchone()
            if not batch or batch["control"] != "run":
                return False
            prior = self._prior(db, path)
            if not prior or prior["holder"]:
                return False
            if prior["batch_id"] != batch_id and prior["claimed"] is not None:
                if json.loads(prior["data"])["phase"] not in _COMPLETED:
                    return False
            busy = 0
            requested = set(resources)
            releasing = stage == "release"
            target = _mainline(batch) if releasing else None
            rows = db.execute(
                """SELECT path, holder, release_pending, info FROM tasks
                   JOIN batches ON batches.id = tasks.batch_id
                   WHERE holder IS NOT NULL OR (? AND release_pending)""",
                (releasing,),
            )
            for row in rows:
                same_target = releasing and _mainline(row) == target
                if same_target and row["release_pending"] and row["path"] != path:
                    return False
                if not row["holder"]:
                    continue
                active = json.loads(row["holder"])
                if requested.intersection(active["resources"]):
                    return False
                if same_target and active["stage"] == "release":
                    return False
                if not releasing and active["stage"] == stage:
                    busy += 1
            if busy >= limit:
                return False
            holder = {
                "owner": self.owner,
                "pid": os.getpid(),
                "node": socket.gethostname(),
                "claimed_at": time.time(),
                "stage": stage,
                "resources": resources,
            }
            result = db.execute(
                "UPDATE tasks SET holder = ?, claimed = ? WHERE batch_id = ? AND path = ?",
                (json.dumps(holder), holder["claimed_at"], batch_id, path),
            )
            return result.rowcount == 1

    def release(self, batch_id: str, path: str) -> None:
        self._release(batch_id, path, recover=False)

    def recover(self, batch_id: str, path: str) -> None:
        self._release(batch_id, path, recover=True)

    def _release(self, batch_id: str, path: str, *, recover: bool) -> None:
        with self._transaction(write=True) as db:
            row = self._owned(db, batch_id, path, recover=recover)
            if not row["holder"]:
                return
            task = _checkpoint(row, interrupted=recover)
            db.execute(
                "UPDATE tasks SET holder = NULL, data = ? WHERE batch_id = ? AND path = ?",
                (json.dumps(task), batch_id, path),
            )

    def record(
        self, batch_id: str, path: str, call_id: str, role: str, usage: dict, seconds: float
    ) -> None:
        with self._transaction(write=True) as db:
            db.execute(
                """INSERT INTO calls VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(batch_id, path, call_id) DO NOTHING""",
                (batch_id, path, call_id, role, seconds, *(usage.get(key) for key in _METRICS)),
            )

    def budget_reached(self, batch_id: str, path: str, limits: dict) -> bool:
        with self._transaction() as db:
            calls = db.execute("SELECT * FROM calls WHERE batch_id = ?", (batch_id,)).fetchall()
        return bool(_reached(calls, path, limits))

    def raise_budget(self, batch_id: str, updates: dict) -> None:
        validate_budget(updates)
        if not updates:
            raise ValueError("必须提供非空 budget")
        with self._transaction(write=True) as db:
            batch = self._read(db, batch_id)
            limits = batch["info"]["config"].get("budget", {})
            paused = [path for path, task in batch["tasks"].items()
                      if not task["owner"] and (task["phase"] == "budget" or task.get("cleanup") == "budget")]
            calls = db.execute("SELECT * FROM calls WHERE batch_id = ?", (batch_id,)).fetchall()
            reached = set().union(*(_reached(calls, path, limits) for path in paused))
            for key, value in updates.items():
                if key not in limits or value < limits[key] or (value != limits[key] and key not in reached):
                    raise ValueError(f"只能上调已触发的预算 {key}")
            limits.update(updates)
            db.execute("UPDATE batches SET info = ? WHERE id = ?", (json.dumps(batch["info"]), batch_id))
            for path in paused:
                if _reached(calls, path, limits):
                    continue
                task = json.loads(self._owned(db, batch_id, path)["data"])
                if task["phase"] == "budget":
                    task["phase"] = task.pop("checkpoint")
                else:
                    task["cleanup"] = "pending"
                task["reason"] = ""
                db.execute("UPDATE tasks SET data = ? WHERE batch_id = ? AND path = ?",
                           (json.dumps(task), batch_id, path))

    def report(self, batch_id: str) -> dict:
        with self._transaction(write=not self.readonly) as db:
            report = self._read(db, batch_id)
            calls = db.execute("SELECT * FROM calls WHERE batch_id = ?", (batch_id,)).fetchall()
            by_path = defaultdict(list)
            for call in calls:
                by_path[call["path"]].append(call)
            report["usage"] = _usage(calls)
            for path, task in report["tasks"].items():
                task["usage"] = _usage(by_path[path])
            report.update(_summarize(report["tasks"]))
            if len(report["tasks"]) == 1:
                report.update(_single_result(report))
            if not self.readonly:
                output = (self.directory / batch_id).resolve()
                if output.parent != self.directory:
                    raise ValueError(f"Invalid batch directory: {batch_id}")
                output.mkdir(exist_ok=True)
                files = {
                    "result.json": json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                    "report.md": _markdown(report),
                }
                for name, content in files.items():
                    temporary = output / f".{name}.{self.owner}"
                    try:
                        temporary.write_text(content, encoding="utf-8")
                        temporary.replace(output / name)
                    finally:
                        temporary.unlink(missing_ok=True)
            return report
