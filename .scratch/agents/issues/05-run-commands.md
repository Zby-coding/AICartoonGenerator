# 05 · 实时记录调用并独立执行检查

Status: ready-for-agent
Blocked by: 无
Module: agent
Files: ["scripts/agent_loop/commands.py","verify/test_agent_commands.py"]
Checks: [["python","-B","-m","unittest","verify.test_agent_commands"]]

## Handoff

- [Agent 协作自动化 V1.0](../spec.md) Q4、Q14、Q16、Q24。参照[协作手册](../../../docs/agents/collaboration.md)、[术语表](../../../asset/docs/01-产品与术语/GLOSSARY.md)和 [ADR-0003](../../../asset/docs/04-规格与任务/ADR-0003-任务调度与发布权限.md)。
- 规格基线 `80d9fad0c8d488f07a7d2f61893825338c4006c1`，本地集成分支 `integration/agent-workflow`，实现分支 `codex/agent/05-run-commands`。开工时固定集成分支提交，并在报告记录该 SHA。
- 范围包含 scripts/agent_loop/commands.py、verify/test_agent_commands.py。Python 标准库，隔离仓库或临时目录，无 GPU、无实际发布。先复现未实现行为再逐项实现，运行卡头检查和 `git diff --check`。
- 实现报告追加在本卡，交 Claude 审查。主线交付按批次授权另行处理。

## 验收标准

- [ ] 跨平台执行参数数组和标准输入，分别实时保存正文、诊断、退出码、耗时和可用的计量证据。保持中文与带空格路径。
- [ ] 阶段超时后确认原进程与子进程已停止，防止重复调用。无法确认时标出待核验现场。
- [ ] 使用独立进程校验卡片要求的检查，结果绑定固定 SHA。验证检查失败、超时和无用量数据的行为。

## Comments
