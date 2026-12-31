# 06 · 保存检查点与任务执行权

Status: ready-for-agent
Blocked by: 02
Module: agent
Files: ["scripts/agent_loop/state.py","verify/test_agent_state.py"]
Checks: [["python","-B","-m","unittest","verify.test_agent_state"]]

## Handoff

- [Agent 协作自动化 V1.0](../spec.md) Q2、Q4～Q8、Q10、Q14、Q20、Q23～Q25。参照[协作手册](../../../docs/agents/collaboration.md)、[术语表](../../../asset/docs/01-产品与术语/GLOSSARY.md)和 [ADR-0003](../../../asset/docs/04-规格与任务/ADR-0003-任务调度与发布权限.md)。
- 规格基线 `80d9fad0c8d488f07a7d2f61893825338c4006c1`，本地集成分支 `integration/agent-workflow`，实现分支 `codex/agent/06-track-tasks`。开工时固定集成分支提交，并在报告记录该 SHA。
- 范围包含 scripts/agent_loop/state.py、verify/test_agent_state.py。Python 标准库，隔离仓库或临时目录，无 GPU、无实际发布。先复现未实现行为再逐项实现，运行卡头检查和 `git diff --check`。
- 实现报告追加在本卡，交 Claude 审查。主线交付按批次授权另行处理。

## 验收标准

- [ ] 在仓库外的共享 SQLite 保存批次、任务和检查点。并发领取同一任务只成功一次，互斥资源与并发额度按阶段管理。
- [ ] 记录操作意图与结果。中断恢复核验执行权，跨批次识别相同卡，暂停、停止、重试均保留已有证据。
- [ ] 调用用量可去重，预算达到后停止新调用。导出状态与 Markdown、JSON 报告，数据缺失显示未知。

## Comments

## Implementation Report

- 分支：`codex/agent/06-track-tasks`，开工基线 `342316bf4138d19918e147e959d4c5b4ba81f2a5`。
- 实现提交：`cf2785252f649424139c392f181c03b371368313`。已在任务分支合入 `integration/agent-workflow` 的 `55ffecad25182f97d3d43b2190190683600a2dcb`，合并提交 `fba192125e0f01e43ae32b9f0eb58b19484c57a6`。
- 变更文件：`scripts/agent_loop/state.py`、`verify/test_agent_state.py`，本卡追加用法和证据。
- 验证结果：首次运行缺少 `scripts.agent_loop.state`。随后分别复现并发额度为 2 时 8 次领取均成功、不同卡同时发布、重复批次掩盖旧检查点等问题。macOS Python 3.12.15 运行 `python3.12 -B -m unittest verify.test_agent_state`，提交前 12 项通过（0.633 秒），合入后 12 项通过（0.530 秒）。`git diff --check`、`git diff --cached --check`、`git diff --check integration/agent-workflow HEAD` 均退出 0。两个 Python 文件通过 3.10 语法解析。
- 最小实现：沿用任务字典、调用用量键和单卡结果字段。标准库 SQLite 短事务同时核对任务、持有者、额度、资源与发布条件，调用按批次、卡路径及调用 ID 去重。测试使用临时目录、线程和实际退出的本地 Python 子进程。
- 文档：见[本卡用法与核验](#用法与核验)，包括调度端的恢复与发布约定。
- 音视频：不适用。此次仅保存调度状态、计量和报告，未执行素材生成、配音、合成或导出，没有媒体速度、画质、音质和同步变化可测。
- 风险与待决：Windows 持有者核验待 Windows 环境实跑。调用端负责核实外部操作、进程树及对应提交的 CI。独立审阅由上层在集成分支执行，待审。

### 用法与核验

同一仓库各工作树共用一个仓库外目录。预检用 `Store(directory, readonly=True)`，空库 `latest()` 返回空字符串，`prior(path)` 返回 `None`，首次查询不落盘。已有记录时 `prior` 返回任务字段及 `batch_id`，占用中包含 `owner`、`pid`、`node`、`stage`、`resources` 与 `claimed_at`。未交付的已领卡按原批次接续。

调度用 `Store(directory).create(batch_id, info, tasks)` 保存配置、授权和初始阶段。共享同一个 Store 实例调用 `claim(batch_id, path, stage, resources, limit)`，成功后用 `save(batch_id, path, **changes)` 分别保存意图和结果，再 `release(batch_id, path)`。核实进程树后才用 `recover(batch_id, path)` 回收已退出的持有者，存活或归属不明时抛出 `RuntimeError`。`control` 接受 `pause`、`stop`、`run`，`read` 读取同一快照。

发布阶段传 `stage="release"`。用相同的 `info.root` 和 `info.target` 标识主线，在释放执行权前保存 `release_pending=True`。CI 等待或失败时保留该标记，原卡继续查询或修复，必要 CI 通过后保存 `release_pending=False`。其他卡仍可实施、测试和审查。

每次调用结束后用 `record(batch_id, path, call_id, role, usage, seconds)` 入账。新调用前检查 `budget_reached(batch_id, path, limits)` 的 `task_tokens`、`batch_tokens`、`task_usd`、`batch_usd`，按已知输入加输出及已知费用判定，缓存单列。保存有效审查的 `rounds` 与 `verdict` 供统计使用。`report(batch_id)` 返回快照、`usage`、`stage_seconds`、`progress` 和 `review`，写入 `<directory>/<batch_id>/report.md` 和 `result.json`。缺失计量显示“未知”或 `null`。重跑卡头测试可核对并发、恢复、预算、发布栅栏与两种导出。
