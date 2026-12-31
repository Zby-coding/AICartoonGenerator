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

## Implementation Report

- 分支 `codex/agent/02-read-tasks`，开工时的集成基线为 `74c811a13ff93f95670ad55932def1a602c079ca`，实现提交为 `3de3c7295daf7dc41bc989ece061d519248aa92d`。
- 变更文件为 `scripts/agent_loop/tickets.py` 和 `verify/test_agent_tickets.py`。本卡单独提交报告。
- 最小实现：沿用现有卡头、审查记录和旧版本分支命名，使用 Git 读取固定树中的文件对象。Python 标准库解析条件，同一份依赖图逻辑用于发现循环和统计受阻后继。
- 文档：本卡的[用法与验证](#用法与验证)记录了调用方式、完成依据和测试入口。
- 音视频：本轮只读取 Markdown 并计算任务顺序，未经过生成、配音或导出流程，速度、画质、音质及音画同步检查均不适用。

### 用法与验证

从 `scripts.agent_loop.tickets` 导入 `load_tickets` 和 `ordered`。调用 `tickets = load_tickets(Path.cwd(), base_sha, ".scratch/agents/spec.md")`，也可传仓库相对功能目录、任务卡目录、版本规格或单卡路径。单卡会读入同目录依赖，调用方按 `ticket.path` 筛选目标。检查 `ticket.error` 获取原文和冲突位置。

用已核验主线 CI 的完成编号集合调用 `tickets["02"].satisfied(completed)`。历史裁决和已审提交供交付核验。把环境及资源匹配的编号映射为 `(是否返工, 已等待秒数)`，交给 `ordered(tickets, completed, candidates)`。每次释放资源后重新计算，按优先级、受阻后继数、返工、等待时长和编号排序。直接和间接受阻后继按编号去重，已满足的 OR 分支退出计数。

### 检查记录

- 首次运行 `python3.12 -B -m unittest verify.test_agent_tickets` 复现 `ModuleNotFoundError`。按公开接口逐项先复现再实现，最终在 macOS Python 3.12.15 上 12 项通过，0 失败、0 跳过，退出码 0。
- 用 `python3.12 -B -c` 调用 `load_tickets` 只读核对开工基线的 studio-ui、P2.2、P2.3、P2.4 共 31 张卡，解析错误 0。P2.2 第 15 卡的四组完成条件、P2.4 第 03 卡的双前置条件、P2.4 第 04 卡和 studio-ui 的已审提交断言均通过。
- `git diff --check`、`git diff --cached --check` 和 `git diff --check 74c811a13ff93f95670ad55932def1a602c079ca HEAD` 均无输出，退出码 0。
- 偏差与边界：本机用 `python3.12` 执行卡头的 `python` 命令。Windows 验证及集成分支独立审阅待上层执行。
