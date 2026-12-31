# 09 · 验收跨平台开发流程并接入 CI

Status: ready-for-agent
Blocked by: 04 AND 08
Module: agent
Files: ["docs/agents/collaboration.md","verify/test_agent_acceptance.py"]
Checks: [["python","-B","-m","unittest","verify.test_agent_acceptance"]]

## Handoff

- [Agent 协作自动化 V1.0](../spec.md) Q1～Q28 中的 V1.0 范围、验收场景。参照[协作手册](../../../docs/agents/collaboration.md)、[术语表](../../../asset/docs/01-产品与术语/GLOSSARY.md)和 [ADR-0003](../../../asset/docs/04-规格与任务/ADR-0003-任务调度与发布权限.md)。
- 规格基线 `80d9fad0c8d488f07a7d2f61893825338c4006c1`，本地集成分支 `integration/agent-workflow`，实现分支 `codex/agent/09-verify-workflow`。开工时固定集成分支提交，并在报告记录该 SHA。
- 范围包含 docs/agents/collaboration.md、.github/workflows/check.yml、verify/test_agent_acceptance.py，必要的兼容修正。Python 标准库，隔离仓库或临时目录，无 GPU、无实际发布。先复现未实现行为再逐项实现，运行卡头检查和 `git diff --check`。
- 实现报告追加在本卡，交 Claude 审查。主线交付按批次授权另行处理。

## 验收标准

- [ ] 补齐从普通和版本任务卡启动、历史审批兼容、发布失败及恢复的验收案例，回归旧 PowerShell 入口。
- [ ] Windows CI 运行现有单卡回归，macOS 和 Windows 运行新控制器测试。记录执行与跳过情况。
- [ ] 提供可照做的使用、配置、权限、恢复和验证说明，标出真实硬件与未来版本边界。

## Comments
