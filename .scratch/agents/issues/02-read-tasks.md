# 02 · 读取任务卡并计算可执行顺序

Status: ready-for-agent
Blocked by: 无
Module: agent
Files: ["scripts/agent_loop/tickets.py","verify/test_agent_tickets.py"]
Checks: [["python","-B","-m","unittest","verify.test_agent_tickets"]]

## Handoff

- [Agent 协作自动化 V1.0](../spec.md) Q5、Q6、Q17～Q19、Q22。参照[协作手册](../../../docs/agents/collaboration.md)、[术语表](../../../asset/docs/01-产品与术语/GLOSSARY.md)和 [ADR-0003](../../../asset/docs/04-规格与任务/ADR-0003-任务调度与发布权限.md)。
- 规格基线 `80d9fad0c8d488f07a7d2f61893825338c4006c1`，本地集成分支 `integration/agent-workflow`，实现分支 `codex/agent/02-read-tasks`。开工时固定集成分支提交，并在报告记录该 SHA。
- 范围包含 scripts/agent_loop/tickets.py、verify/test_agent_tickets.py。Python 标准库，隔离仓库或临时目录，无 GPU、无实际发布。先复现未实现行为再逐项实现，运行卡头检查和 `git diff --check`。
- 实现报告追加在本卡，交 Claude 审查。主线交付按批次授权另行处理。

## 验收标准

- [ ] 从指定 Git 提交读取普通与版本任务卡，区分状态头、历史审查和执行阶段，识别旧格式与两种加粗写法。
- [ ] 按 Q18 解析 AND、OR、范围、组合及既有中文条件。引用缺失、循环或字段歧义只阻塞有关任务。兼容已有卡的额外信息。
- [ ] 只在可调度集合中按指定优先级、受阻后继数量、返工、等待时长及编号排序。覆盖 Q19 六卡示例、P2.2-15 和 P2.4-03。
- [ ] 提供业务分支名、检查命令和资源要求供调度器使用。读取与预检均无副作用。

## Comments
