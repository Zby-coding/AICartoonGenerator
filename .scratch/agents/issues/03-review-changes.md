# 03 · 核实实现证据和审查结论

Status: ready-for-agent
Blocked by: 无
Module: agent
Files: ["scripts/agent_loop/review.py","verify/test_agent_review.py"]
Checks: [["python","-B","-m","unittest","verify.test_agent_review"]]

## Handoff

- [Agent 协作自动化 V1.0](../spec.md) Q8、Q13、Q15、Q16。参照[协作手册](../../../docs/agents/collaboration.md)、[术语表](../../../asset/docs/01-产品与术语/GLOSSARY.md)和 [ADR-0003](../../../asset/docs/04-规格与任务/ADR-0003-任务调度与发布权限.md)。
- 规格基线 `80d9fad0c8d488f07a7d2f61893825338c4006c1`，本地集成分支 `integration/agent-workflow`，实现分支 `codex/agent/03-review-changes`。开工时固定集成分支提交，并在报告记录该 SHA。
- 范围包含 scripts/agent_loop/review.py、verify/test_agent_review.py。Python 标准库，隔离仓库或临时目录，无 GPU、无实际发布。先复现未实现行为再逐项实现，运行卡头检查和 `git diff --check`。
- 实现报告追加在本卡，交 Claude 审查。主线交付按批次授权另行处理。

## 验收标准

- [ ] 校验原任务卡只追加当轮报告，复用现行中英文必填证据规则。阻止修改原验收、缺少证据、重复报告或伪造审查结论。
- [ ] 从独立的审查正文解析唯一末行裁决，核对两轴、阻塞段与稳定编号。首轮、增量复审、最终完整复审能逐项核销和复验。
- [ ] 复现 3、5、7、9、10 轮与同一问题连续两次返工未解决的升级规则，区分技术重试。

## Comments
