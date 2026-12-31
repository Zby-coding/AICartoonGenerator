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

## Implementation Report — 第 1 轮

- 分支 `codex/agent/05-run-commands`，开工基线 `74c811a13ff93f95670ad55932def1a602c079ca`。
- 实现提交 `631a1b4a68d70020f4f764dd371b1699e0924c65`。在任务分支合入 `integration/agent-workflow` 的 `342316bf4138d19918e147e959d4c5b4ba81f2a5`，合并提交 `a71fbcb17150f91709cdbab843ea4841d0fa1c1f`。
- 变更文件为 [commands.py](../../../scripts/agent_loop/commands.py)、[test_agent_commands.py](../../../verify/test_agent_commands.py) 和本卡的追加报告。
- 最小实现：每次调用复用标准库 `subprocess.Popen` 和文件重定向，检查和模型调用共用同一接口。macOS 使用独立进程组，Windows 启动器加入命名作业对象后再运行参数数组。
- 文档：本卡的[调用与恢复](#调用与恢复)记录参数、日志和暂停条件，[检查记录](#检查记录)给出复验命令。
- 音视频：本卡只运行本地命令并记录文本和进程状态，未涉及生成、配音、合成或导出，速度、画质、音质、字幕与同步对比均不适用。
- 风险与待决事项为 Windows 作业对象仍需在 Windows 实测，macOS 进程组只能核对留在组内的后代。独立审阅交上层在集成分支执行。

### 调用与恢复

从 `scripts.agent_loop.commands` 导入 `execute`、`active`、`claude_text` 和 `UnsafeProcessError`。每项检查、每次重试使用独立的无扩展名路径前缀，调用 `execute(argv, cwd, log=prefix, timeout=60, sha=head)`，其中 `cwd` 和 `prefix` 为 `Path`，`head` 为待验证提交。可用 `input_text` 传 UTF-8 标准输入，用 `env` 传子进程环境。读取 `Result.code`、`stdout`、`stderr`、`seconds`、`usage` 和 `timed_out`。启动失败返回 127。仅在退出码为 0 且未超时时判定检查通过。

实时查看同前缀的 `.stdout.log` 和 `.stderr.log`。有输入时另存 `.prompt.txt`。`.json` 原子记录参数、工作目录、SHA、启动时间、PID 和结束证据。恢复时核对 SHA 与参数，按 `finished_at` 和 `code` 识别完成记录。未完成时调用 `active(prefix)`，返回真则等待，返回假则核对实际执行结果。遇到 `UnsafeProcessError` 暂停并检查原记录与进程树。

`usage` 统一记录 `input_tokens`、`output_tokens`、`cached_input_tokens` 和 `cost_usd`，缺失值为 JSON `null`。Codex 按正文中的 `turn.completed` 累计。对 Claude 调用使用 `claude_text(result)` 取得成功的 JSON 正文或纯文本，错误结果抛出 `ValueError`。

### 检查记录

- macOS、Python 3.12.15。首次执行 `python3.12 -B -m unittest verify.test_agent_commands` 复现 `ModuleNotFoundError`，逐项实现后 14 项通过，合入集成提交后复跑 14 项通过、0 跳过。
- `python3.12 -B -m unittest verify.test_agent_tickets verify.test_agent_review` 合入后 34 项通过、0 跳过。
- `git diff --check`、`git diff --cached --check` 和 `git diff --check integration/agent-workflow..HEAD` 均退出 0。
- 本地 Python 子进程复现检查退出码 7、运行中跨进程读取两路日志、超时后父子 PID 消失、遗留子进程和权限异常暂停。计量与审查正文使用模拟输出，未调用真实模型。
