# 04 · 跨工作树串行执行视频推理

Status: ready-for-agent
Blocked by: 无
Module: agent
Files: ["backend/manai/batch_lock.py","verify/test_agent_video_lock.py"]
Checks: [["python","-B","-m","unittest","verify.test_agent_video_lock"]]

## Handoff

- [Agent 协作自动化 V1.0](../spec.md) Q20、Q21。参照[协作手册](../../../docs/agents/collaboration.md)、[术语表](../../../asset/docs/01-产品与术语/GLOSSARY.md)和 [ADR-0003](../../../asset/docs/04-规格与任务/ADR-0003-任务调度与发布权限.md)。
- 规格基线 `80d9fad0c8d488f07a7d2f61893825338c4006c1`，本地集成分支 `integration/agent-workflow`，实现分支 `codex/agent/04-lock-video`。开工时固定集成分支提交，并在报告记录该 SHA。
- 范围包含 backend/manai/batch_lock.py、verify/test_agent_video_lock.py 以及直接视频入口（按需）。Python 标准库，隔离仓库或临时目录，无 GPU、无实际发布。先复现未实现行为再逐项实现，运行卡头检查和 `git diff --check`。
- 实现报告追加在本卡，交 Claude 审查。主线交付按批次授权另行处理。

## 验收标准

- [ ] 同一台机器的各工作树和服务共用视频推理锁，覆盖 Wan 与 H3 的生产入口。其他验收目录锁保留各自作用域。
- [ ] 用两个进程和不同工作树验证等待、退出后释放和异常结束可接管。使用临时目录验证互斥，单独说明真实媒体证据范围。

## Comments
