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
