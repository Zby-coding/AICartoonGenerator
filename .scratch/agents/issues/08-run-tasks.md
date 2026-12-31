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

## Implementation Report

- 分支：`codex/agent/08-run-tasks`，开工基线 `ebd743f4273c166d1a9b861bc942f35d83f5124e`，实现提交 `23e44b37ef582b0938a41d2a5207af885cf02326`。
- 在任务分支用 `git merge --no-edit integration/agent-workflow` 合入含 04 的 `8321ace8b6c9c3fb0cf7f5b49d28e44411317822`，合并提交 `f6f4f0b16e1fbfc68f4c317fd355d1655252a8c4`。
- 变更文件：`scripts/agent.py`、`scripts/agent.json`、`scripts/agent_loop/workflow.py`、`scripts/agent_loop/publication.py`、`scripts/agent_loop/delivery.py`、`verify/test_agent_workflow.py`；本卡仅追加报告。
- 最小实现：复用 02 的卡片与依赖、03 的报告和审查协议、05 的进程日志、06 的 SQLite 领取与预算、07 的交接及发布核验。调度和发布分开，复用 `delivery.workflow_runs(..., command=...)` 注入 gh 前缀，未另写 CI 查询器。
- 文档：见本卡[用法与权限](#用法与权限)和[验证记录](#验证记录)。
- 音视频：本卡只调度进程和验证提交。视频锁回归使用替身，未生成、配音或导出媒体，无可比较的实际耗时、画质、音质及同步数据。
- 风险与边界：macOS 验证；Windows、真实 Agent 登录与自动审批、远端发布及真实 CI 未实测。没有调用付费模型或推送项目远端。独立审阅交集成分支处理。

### 用法与权限

在任一工作树的仓库根目录使用 Python 3.10+，`TARGET` 为已提交的单卡、任务目录或规格路径，含空格时加引号。单卡和批次共享记录。命令向 stdout 写 JSON，进度与报告位置发往 stderr。

```text
python -B scripts/agent.py check|run TARGET [--base-ref master] [--state-dir DIR] [--config FILE] [--max-rounds N] [--publish]
python -B scripts/agent.py status|pause|resume|retry|stop|report [BATCH] [--state-dir DIR]
```

- 先用 `check` 只读预检，不建库、日志或工作树，不启动 Agent。只对可信基线执行 `run`：授权该批次实现、执行已提交卡头 Checks 的 argv 和 Claude 只读审查。每轮在卡尾标明唯一的 `Branch:` 与 `Commit:`（或分支、实现提交），后者指本轮实现 SHA，不是报告提交。补报告只能引用已经固定的实现。
- 默认实现和审查各 2 个并发。Codex 使用 `exec --json --approve-for-me`，前提是本机 CLI 和组织策略允许自动审查。关联工作树的 Git 元数据可能只读，仅要求为本卡精确的 `git add -- 路径` 和 `git commit -m 消息` 请求审批；不可用或拒绝时保留分支、树及日志，交人工核实，不放宽沙箱或跳过审批。
- 不带 `--publish` 时止于批准；在同一状态目录对原目标再次 `run ... --publish` 可接续已批准的交接，不覆盖卡头更严限制。发布要求干净主线与 origin 同步，串行整合、合并及推送。必要 CI 等待或失败时保持发布栅栏，`resume` 只读复查该 SHA；有发布授权的原卡仍失败时用 `retry` 重开修复。无归属的旧报告或缺 SHA 的批准交 Claude 核实。
- 公共配置取固定基线的 `scripts/agent.json`。状态默认为 Git common dir 所属仓库的同级 `<仓库名>-agent-state`，本机覆盖用其中的 `config.json` 或仓库外的 `--config FILE`。仅在可信本机配置中给 `commands.codex/claude/gh` 传 argv 数组替身，勿放密钥。模型与强度按卡片、`models.implementation/review/release`、`models.default` 取值，可用 `allowedModels` 限制模型，`budget` 支持 `task_tokens/batch_tokens/task_usd/batch_usd`。
- 省略批次 ID 使用最近批次；`status` 只读，`pause` 和 `stop` 停止新调度并保留现场，`resume` 核实检查点和在途进程后继续，`report` 从记录生成 `DIR/BATCH/report.md` 和 `result.json`。关注各卡 `phase`，仅 `done` 表示已通过必要主线 CI。

### 验证记录

- 先用临时 Git、裸库及假进程复现：错误分支、全零 SHA、重复 SHA 字段、沿用前轮 SHA 和补报告错引基线均误获批准；两张历史卡在新状态目录等待 CI 时互相阻塞。修复后错报不送审，中文短 SHA 可核实，两个历史栅栏在 CI 成功后均解除，连续两次恢复未重发或重审。
- `python3.12 -B -m unittest verify.test_agent_workflow`：合入前 32 项通过（76.264 秒）；合入后 32 项通过（81.465 秒），均退出 0。卡头的 `python` 在本机用 Python 3.12.15 等价执行。
- `python3.12 -B -m unittest verify.test_agent_tickets verify.test_agent_review verify.test_agent_commands verify.test_agent_state verify.test_agent_delivery verify.test_agent_loop verify.test_agent_video_lock`：120 项，97 通过，23 项 Windows PowerShell 专属跳过，退出 0（27.937 秒）。
- 从本地 `master@931e677ef7c5621071dd24a1235f0d30b952238d` 用 `git clone --no-hardlinks` 建隔离裸库和克隆，模拟必要 CI 成功，逐卡执行 `check`、`run` 和两次 `resume`。agents 01、studio-ui 01、P2.4 04 的历史可核验（`done`）；P2.4 01～03 无已审 SHA（`manual`）。六卡共 0 次模型调用，克隆干净，未建任务分支。
- 五个改动的 Python 文件通过 `ast.parse(..., feature_version=(3, 10))`；`git diff --check`、`git diff --cached --check`、`git diff --check integration/agent-workflow HEAD`、`git merge-base --is-ancestor integration/agent-workflow HEAD` 均退出 0。

## Implementation Report — 第 2 轮

- 分支：`codex/agent/08-run-tasks`，本轮快进同步后基线 `a85c9af2b91a9760a820a28659c5a75e2c9f6b65`，修复提交 `e6341b70e1ea3c44cab485f56b7c106a40b75c73`。
- 变更文件：`scripts/agent.py`、`scripts/agent_loop/state.py`、`verify/test_agent_workflow.py` 和本卡。仅在测试文件末尾新增 4 个用例，原 861 行逐字节不变。
- 最小实现：沿用原批次的配置、调用记录和检查点。提额和调用前检查共用预算计算；`Store.raise_budget` 在一次 SQLite 写事务中复核已触发限额、保存增量、恢复有余额且无人持有的暂停项。预检只调整本机清单缺省值。
- 文档：见本卡[显式提额与资源登记](#显式提额与资源登记)，跨平台手册由 09 同步。
- 音视频：仅调整预算和资源预检，使用假命令及临时 Git 仓库；没有实际生成、配音或导出，不涉及画质、声音或同步对比。
- 风险与边界：按已知用量核算，未计量部分不推算；资源清单不探测硬件及服务健康。本轮依据集成复现修正，不是正式审查结论。Windows 实机和独立审阅仍待核实，未启动真实模型或发布项目。

### 显式提额与资源登记

- 先用 `status BATCH` 核对批次、用量及暂停位置。例如批次已用 10 个 Token，原限额 10，仓库外文件写入 `{"budget":{"batch_tokens":50}}`，执行 `python -B scripts/agent.py resume BATCH --config FILE [--state-dir DIR]`。必须显式指定原批次，数值是新上限而非追加量。普通 `resume`、`retry` 和重扫同目标不会自动提额。
- 只读取非空 `budget`，仅能上调本批次已触发的既有限额；省略的上限保留。支持 `task_tokens`、`batch_tokens`（非负整数）、`task_usd`、`batch_usd`（非负有限数）。不能新增、下调或取消上限；不重载命令、模型、资源或发布授权。仍有任一适用限额耗尽则继续暂停。清理暂停保留 `done`，提额后只接续清理。
- 卡头按需声明 `Resources: ["gpu:1","model:h3"]`，在仓库外的本机配置中逐项登记 `{"resources":["gpu:1","model:h3"]}` 后再 `check`、`run`。未登记等同空清单，缺项显示 `environment`。GPU、模型、外部服务由本机确认可用；固定端口、共享输出目录仅作检查阶段互斥标识，列入 `Resources` 时同样需要登记。没有声明资源的旧卡不受影响。

### 本轮验证记录

- 先复现审查前预算冻结、清理暂停无法提额、无效提额未拒绝和缺省清单误判就绪。修复后验证跨批次隔离、保留其他上限、提额不足、拒绝仓库内配置及越权修改、恢复不重复计量或发布；资源四种清单仅跑 `check`，未启动 Agent。
- `python3.12 -B -m unittest verify.test_agent_workflow`：36 项通过，退出 0（88.596 秒）。卡头的 `python` 在本机使用 Python 3.12.15。
- `python3.12 -B -m unittest verify.test_agent_tickets verify.test_agent_review verify.test_agent_commands verify.test_agent_state verify.test_agent_delivery verify.test_agent_loop verify.test_agent_video_lock`：124 项，101 通过，23 项 Windows PowerShell 专属跳过，退出 0（25.628 秒）。
- 三个 Python 文件通过 `ast.parse(..., feature_version=(3, 10))`；`git diff --check`、`git diff --cached --check`、`git diff --check integration/agent-workflow HEAD`、`git merge-base --is-ancestor integration/agent-workflow HEAD` 均退出 0。
