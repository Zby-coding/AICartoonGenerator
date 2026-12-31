def _usage_lines(record: dict) -> list[str]:
    usage = record["usage"]
    lines = []
    for stage, seconds in record["stage_seconds"].items():
        duration = "未知" if seconds is None else f"{seconds:.2f} 秒"
        lines.append(f"- {stage} 耗时 {duration}")
    for name, stats in [("合计", usage), *usage["roles"].items()]:
        values = {key: value if value is not None else "未知" for key, value in stats.items()}
        lines.append(
            f"- {name} 调用 {stats['calls']} 次，耗时 {stats['seconds']:.2f} 秒，"
            f"输入 {values['input_tokens']}，输出 {values['output_tokens']}，"
            f"缓存 {values['cached_input_tokens']}，费用（USD）{values['cost_usd']}"
        )
    return lines


def markdown(report: dict) -> str:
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
    for path, evidence in report.get("mainline_pending", {}).items():
        lines.append(f"- 主线发布暂停：{path} @ {evidence['merge_commit']}，{evidence['reason']}")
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
