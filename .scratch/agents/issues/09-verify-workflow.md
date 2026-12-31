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

## Implementation Report

- Branch: codex/agent/09-verify-workflow
- Commit: 0073dfd1058ec75be339429c99a13028af1d8486
- 开工基线：`a85c9af2b91a9760a820a28659c5a75e2c9f6b65`。在本任务树合入本地集成尖端 `7565a661c933351c2d5457eb805ae3663a05b154`，合并记录 `a87f9ec698eeafd4487074c3e00be2fbfd758961`，复验包含 08 的资源和预算修正。
- Changed files: `docs/agents/collaboration.md`、`.github/workflows/check.yml`、`scripts/agent_loop/commands.py`、`scripts/agent_loop/state.py`、`scripts/agent_loop/delivery.py`、`verify/test_agent_acceptance.py`、`verify/test_agent_workflow.py`、`verify/test_agent_commands.py`、`verify/test_agent_loop.py`。
- 验收：临时 Git 仓库、裸库和假 CLI 复验六卡依赖、02/03 并行、六次主线合并与推送、批准不解锁下游、跨树授权、主线前移复审、旧卡证据和拒推重试。分别在实现提交后、审查提交后、推送后和待 CI 时终止测试控制器，连续恢复并核对提交历史、调用和日志，未重复合并或推送。
- 复现与修复：`core.autocrlf=true` 下，中文版本卡的 CRLF 报告返工和 LF 报告首次交接均曾报 `Original ticket changed`。仅在 Git 过滤结果证实 CRLF 转换时容许原文换行等价，校验精确审查后缀、追加差异、唯一父提交和预期树；中断后篡改暂存内容仍被拒绝。Windows Job 不存在时还须核实 PID 已退出，存活或无法核实则保留现场。
- Checks run: macOS 合入后 Python 3.10.22 `python -B -m unittest verify.test_agent_acceptance` 10/10 通过；Python 3.12.15 `python3.12 -B -X utf8 -m unittest verify.test_agent_acceptance` 10/10 通过。
- 检查结果：Python 3.10.22 `python -B -X utf8 -m unittest discover -s verify -p "test_agent*.py"` 共 170 项，147 通过、23 项 Windows PowerShell 专属回归跳过。CI 矩阵 YAML 解析、手册链接和示例 JSON、`git diff --check` 及相对集成尖端的差异检查通过。在 macOS 模拟 Windows 计数门禁，整组跳过报 0/23 并退出 1，未计为通过。
- Minimality: 复用原工作流的临时 Git 和假 CLI 夹具、已有 PID 退出核验及交接树校验，只增加中断信号、跨平台兼容和验收所需检查；无新增依赖，不改旧单卡入口或五个分流标签。
- Documentation: 见[协作手册](../../../docs/agents/collaboration.md)。在仓库根目录按平台定义 `agent`，先 `agent check CARD`，获授权后 `agent run CARD`，用返回的批次号执行 `agent status BATCH`、`agent resume BATCH`、`agent report BATCH`。发布需另授 `--publish`。本机逐项登记资源；预算暂停须显式用 `agent resume BATCH --config FILE` 上调已触发限额。离线复验使用卡头命令，无须登录模型。
- Media: 不涉及生成、配音、合成或导出；视频锁使用模拟服务，只验证互斥和恢复，不代表 GPU 速度、质量或音画同步实测。
- Risks: Windows 实机及其 PowerShell 回归、外部 CI、真实模型和远端发布未执行，独立审阅交上层。选取手册示例时另试 `python -B -X utf8 -m unittest discover -s frontend/tests -p test_p24_backup_restore.py`，macOS 报 6 次失败、18 次错误、1 项跳过，涉及 `/dev/fd/3` 和目录权限；改用已复验的协作验收示例，未改备份模块。
