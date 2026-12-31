# 08 · 运行与恢复单机需求批次

Status: ready-for-agent
Blocked by: 02 AND 03 AND 05 AND 06 AND 07
Module: agent
Files: ["scripts/agent.py","verify/test_agent_workflow.py"]
Checks: [["python","-B","-m","unittest","verify.test_agent_workflow"]]

## Handoff

- [Agent 协作自动化 V1.0](../spec.md) Q1～Q27 中的 V1.0 范围。参照[协作手册](../../../docs/agents/collaboration.md)、[术语表](../../../asset/docs/01-产品与术语/GLOSSARY.md)和 [ADR-0003](../../../asset/docs/04-规格与任务/ADR-0003-任务调度与发布权限.md)。
- 规格基线 `80d9fad0c8d488f07a7d2f61893825338c4006c1`，本地集成分支 `integration/agent-workflow`，实现分支 `codex/agent/08-run-tasks`。开工时固定集成分支提交，并在报告记录该 SHA。
- 范围包含 scripts/agent.py、scripts/agent_loop/ 下的调度入口、命令包装、verify/test_agent_workflow.py。Python 标准库，隔离仓库或临时目录，无 GPU、无实际发布。先复现未实现行为再逐项实现，运行卡头检查和 `git diff --check`。
- 实现报告追加在本卡，交 Claude 审查。主线交付按批次授权另行处理。

## 验收标准

- [ ] 实现 check、run、status、pause、resume、retry、stop、report 八个入口。项目及本机配置分离，单卡与批次共用状态，兼容旧单卡流程。
- [ ] 接入真实 Codex 和 Claude 进程，按授权和资源调度，独立测试固定提交、返工、交接、发布与 CI 证据核验。已批准和已完成分别处理，断点恢复避免重复操作。
- [ ] 在临时仓库用可控进程覆盖并发、故障隔离、三次技术重试、预算暂停、状态查询、CI 失败及恢复。

## Comments
