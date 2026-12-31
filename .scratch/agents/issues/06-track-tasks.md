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
