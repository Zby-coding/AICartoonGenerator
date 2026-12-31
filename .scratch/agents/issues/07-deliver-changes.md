# 07 · 核验工作树和交付证据

Status: ready-for-agent
Blocked by: 02
Module: agent
Files: ["scripts/agent_loop/delivery.py","verify/test_agent_delivery.py"]
Checks: [["python","-B","-m","unittest","verify.test_agent_delivery"]]

## Handoff

- [Agent 协作自动化 V1.0](../spec.md) Q5～Q7、Q9、Q22、Q27。参照[协作手册](../../../docs/agents/collaboration.md)、[术语表](../../../asset/docs/01-产品与术语/GLOSSARY.md)和 [ADR-0003](../../../asset/docs/04-规格与任务/ADR-0003-任务调度与发布权限.md)。
- 规格基线 `80d9fad0c8d488f07a7d2f61893825338c4006c1`，本地集成分支 `integration/agent-workflow`，实现分支 `codex/agent/07-deliver-changes`。开工时固定集成分支提交，并在报告记录该 SHA。
- 范围包含 scripts/agent_loop/delivery.py、verify/test_agent_delivery.py。Python 标准库，隔离仓库或临时目录，无 GPU、无实际发布。先复现未实现行为再逐项实现，运行卡头检查和 `git diff --check`。
- 实现报告追加在本卡，交 Claude 审查。主线交付按批次授权另行处理。

## 验收标准

- [ ] 在独立 Git 仓库验证固定基线、业务分支及工作树、提交后代和干净状态。只追加审查记录，校验唯一父提交和文件树。
- [ ] 恢复时核对提交、原卡、实际主线及对应 CI，区分未交接、待发布、已发布待验证、失败重开、已完成和历史待核验。
- [ ] Claude 串行发布前核对授权与最新基线。整合后新 SHA 重新测试和审查。用隔离 Git、模拟 CI 验证提交关系、无授权、分支移动及故障恢复。

## Comments

## Implementation Report

- 分支：`codex/agent/07-deliver-changes`，开工基线 `58a9871535b5e9b843477ad5160937a1cf2bdad3`，实现提交 `351670eb46dc19c77af4ba951db34506511fda9e`。在任务分支通过 `1561f12abd262ab9d8fec27ccfbf77b930c0a797` 合入本地集成提交 `12766eabd1f2b694b8d73340a27c6dc28406496b`。
- 变更文件：`scripts/agent_loop/delivery.py`、`verify/test_agent_delivery.py` 和本卡。
- 最小实现：复用任务读取器的 `Ticket` 和 Git 对象，按唯一父、文件模式、原卡字节和树核对交接。发布、整合及清理只生成授权动作提示，进度依据实际引用及工作流结果。依赖限 Python 标准库和现有命令行工具。
- 文档：见本卡[调度器联调与验证](#调度器联调与验证)，包括中断恢复、必要工作流与清理检查。
- 音视频：不适用。本轮处理 Git 和 CI 证据，执行路径不涉及生成、配音、合成、字幕或导出。
- 检查结果：先复现模块缺失，随后复现钩子改模式后重试误收、旧中文审查误判、过期成功覆盖重跑、CI 查询期间分支移动及外部命令缺少超时。`python3.12 -B -m unittest verify.test_agent_delivery` 25 项通过（17.076s）。`git diff --check`、`git diff --cached --check` 退出 0。
- 集成验证：`python3.12 -B -m unittest verify.test_agent_tickets verify.test_agent_review verify.test_agent_commands verify.test_agent_delivery` 73 项通过（20.522s）。`git diff --check 58a9871535b5e9b843477ad5160937a1cf2bdad3...HEAD` 和 `git merge-base --is-ancestor integration/agent-workflow HEAD` 退出 0。
- 风险与偏差：macOS 临时仓库、本地裸远端和模拟 CI 验证。Windows、真实远端与 GitHub Actions 仍待上层验证。外部引用指向本地缺失对象时暂停核验，待刷新对象后重试。独立审阅由上层在集成分支执行。

### 调度器联调与验证

新任务用 `base = delivery.git(root, "rev-parse", f"refs/heads/{main}")` 固定主线，持久化后调用一次 `delivery.prepare(root, worktree, ticket.branch, base)`。实现提交后以 `delivery.verify_worktree(worktree, ticket.branch, base)` 取得候选 SHA，确认本轮有新提交并独立检查。审查前保存该 SHA，恢复时沿用它和同一轮的已验证裁决。

```python
from scripts.agent_loop import delivery

head = delivery.record_review(worktree, ticket.path, reviewed, round_number, decision)
if decision["verdict"] == "APPROVED":
    release = delivery.Release(worktree, ticket.branch, base, ticket.path, reviewed, head, main)
    step = delivery.release_state(root, release, authorized=allow_release, merge_commit=saved_merge)
    if step["state"] == "ci":
        merged = step["merge_commit"]
        required = [".github/workflows/check.yml"]
        result = delivery.ci_status(root, main, merged, required)
        if result["state"] == "done" and allow_cleanup:
            cleanup = delivery.cleanup_state(root, release, merged, required, authorized=allow_cleanup)
```

首次 `saved_merge=""`，取得合并 SHA 后落盘。持有串行发布权时按仓库、任务、主线和动作核对本批授权。`handoff` 补交接，`await_authorization` 等授权。仅将已授权的 `integrate`、`merge`、`push` 或 `cleanup` 的 `prompt` 交给 Claude 发布实例。每次动作后重查实际状态。`recheck` 用返回的 `base` 和 `head_commit` 重新测试和审查。清理重试遇到 `absent` 跳过远端分支。

重扫时调用 `delivery.historical(root, base, ticket)`。`unreviewed` 继续预检，`manual` 保留原因交人工核验，`ci` 取 `merge_commit` 查远端及 CI。实库只读复查结果为 agents 01 的 `99fdf5b`、studio-ui 01 的 `62713f9 → bb45d29 → 220bda6`、P2.4 04 直接终审的 `931e677`。中文双轴项目符号格式仅用于历史核验。

必要工作流可用名称（默认 `check`）或完整路径。离线测试向 `ci_status` 和 `cleanup_state` 传入 `runner(root, main, merge_commit)`，返回 GitHub Actions 的 `workflow_runs` 列表，示例见 `verify/test_agent_delivery.py` 的 `workflow`。仅匹配主线该 SHA 的 push 运行，按运行 ID 和尝试次数取最新结果。`pending` 继续跟踪，`reopen` 连同 `checks` 和合并 SHA 重开原卡，`done` 解锁依赖。Git 和 gh 命令关闭交互提示，单次超时 30 秒。失败时记录异常的 `cmd`、`output`、`stderr` 及退出码或超时时限，复核现场后再恢复。
