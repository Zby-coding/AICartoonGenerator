# 01 统一 Agent 小任务开发、审查与合并流程

Status: ready-for-agent

## Handoff

- 工单 `.scratch/agents/issues/01-task-lifecycle.md`
- 基线 `master@a646bb4b55a44ed25cb00bdd1d2741b76ba04945`
- 分支 `codex/agents/01-task-lifecycle`
- Codex 在独立工作树创建上述分支，获准将本工单原文落盘并提交。采用手工 handoff，本工单即 Spec。

## 范围

仅修改本工单及以下文件。

- `AGENTS.md`
- `CLAUDE.md`
- `docs/agents/collaboration.md`
- `scripts/agent-loop.ps1`
- `verify/test_agent_loop.py`

复用现有协作流程，保持最小 diff。禁止扩展产品功能、引入常驻自动化或新增调度体系。

## 验收

1. 手工与脚本流程统一。每个小任务独立工作树、独立分支，Codex 编码、自测、提交，Claude 只读审查。返工限定阻塞项，原分支修复后复审。
2. Claude 逐项审查实现必要性、现有能力复用、最少代码和最小 diff，拒绝无关重构及冗余抽象。不得以行数阈值代替审查。Standards、Spec 均通过才批准。
3. 每个小功能提交时完成文档沉淀。每轮 Implementation Report 保留原有证据，并补充最小实现说明、使用及验证方法或对应已提交文档路径、音视频评估。
4. 涉及视频或音频生成、合成、导出的任务，提供同素材、同参数、同环境下改动前后的实际耗时、质量及适用的音画同步验证结果，说明差异与取舍。不适用项须明确理由。
5. 脚本首轮、返工、审查提示同步落实上述要求。扩展 `Assert-ImplementationReport`，逐轮校验新增证据，缺失、空值或无理由的不适用声明均在送审前拒绝。兼容中英文报告。证据真实性及实现质量由 Claude 亲审。
6. 明确记录已审实现 SHA 与追加审查记录后的交接 SHA。后者仅允许增加审查记录。Claude 合并前核对固定提交及差异，发现额外改动必须复审。
7. Claude 终审批准后独立合入 `master`。远端清理严格遵循以下决策。

## 已决事项

- **批准现有自动化边界。** 调度脚本止于审查批准及结果记录，禁止自行 merge、push、delete。Codex 无合并及远端清理权限。
- Claude 在授权范围内完成合并与发布。清理前刷新远端状态，确认远端 `master` 包含已审 SHA 和待删除分支尖端、必要 CI 通过、同名远端任务分支仍指向预期交接 SHA。仅使用绑定完整 ref 与预期 SHA 的精确 `--force-with-lease` 删除该任务分支。任何条件不满足即停止清理并报告。
- 从未发布的任务分支直接跳过远端清理，不为删除而发布。不得删除仓库、主线或其他分支。
- 本工单自身执行同一流程。无待决问题。

## 必需检查

- 测试先行，覆盖首轮及返工提示、审查要求、完整报告通过、各新增证据缺失或空值拒绝、音视频实测与合理不适用、中英文兼容、固定 SHA 交接及原有安全边界。
- `python -m unittest verify.test_agent_loop -v`
- `git diff --check`
- `git diff --check a646bb4b55a44ed25cb00bdd1d2741b76ba04945...HEAD`
- 提交后确认工作树干净。报告记录实际命令、结果、变更文件、风险及交接提交，交 Claude 终审。

## Comments

## Implementation Report — round 1

- 分支：`codex/agents/01-task-lifecycle`；实现提交：`5daf7bd9d9a380d3637fd5e8e86e6d41b302d2ba`。本报告单独提交，该提交为送审点；批准后仅追加审核记录，交接 SHA 由 Git 记录。
- 变更文件：本工单、`AGENTS.md`、`CLAUDE.md`、`docs/agents/collaboration.md`、`scripts/agent-loop.ps1`、`verify/test_agent_loop.py`。
- 最小实现：沿用现有独立工作树和返工循环，复用同一份每轮提示与报告校验；只新增证据门槛和审核记录核对，不另建调度器、部署服务或引入依赖。
- 文档：`docs/agents/collaboration.md` 记录手工及脚本交接、三项必填证据和发布条件。运行该文档的单工单命令，核对工单审核记录和 `result.json` 中的 `reviewed_commit`、`head_commit`。
- 音视频：不适用，仅修改协作规则和调度流程，不改变生成、合成或导出。测试中的媒体数字为模拟输入，不是性能实测。
- 检查结果：先在旧脚本复现缺失已审 SHA、返工漏报、审核提交夹带文件三项失败。修改后 `python -m unittest verify.test_agent_loop -v` 19 项通过；`python -B -X utf8 -m unittest discover -s verify` 53 项通过。
- 检查结果：`npm.cmd --prefix frontend run check`、`npm.cmd --prefix frontend run check:docs`（6 份文档、18 个脚本）、`git diff --check`、`git diff --cached --check`、`git diff --check a646bb4b55a44ed25cb00bdd1d2741b76ba04945...HEAD` 均退出 0；实现提交后 `git status --porcelain` 无输出。
- 风险与边界：脚本只检验证据结构，不靠行数或关键词替代 Claude 亲审。远端核验与删除由 Claude 在批准且授权后独立执行。无范围偏差、无待决问题。

## Review — Claude Code (round 1)

Reviewed commit: 4de26fae220d8c8df8f72f70a95ef27845ad0590
Verdict: CHANGES REQUESTED

Claude 补充复核后撤回首轮批准，以本次复核为准。Blocking findings:

1. `scripts/agent-loop.ps1:209-237` 每轮仅允许一份 Implementation Report，仅在该标题下校验证据，拒绝 `不适用（N/A）`、`N / A` 等无理由占位。
2. `scripts/agent-loop.ps1:316-328` 仅追加审查记录，保留原工单字节、BOM 和换行。
3. `scripts/agent-loop.ps1:608-622` 暂存审查记录后、提交前记录 `git write-tree`，提交后核验唯一父提交及完整树一致，覆盖工单模式变更。
4. `verify/test_agent_loop.py:372-404` 补齐上述反例、BOM/换行保留及 `core.filemode=false` 下钩子修改工单模式的回归测试。

## Implementation Report — round 2

- 分支：`codex/agents/01-task-lifecycle`；返工提交：`bdd7a0f2e7e0a5bf13e7e3e4eca82d638fe79328`。本轮报告另行提交，作为复审点。
- 变更文件：`scripts/agent-loop.ps1`、`verify/test_agent_loop.py`、本工单。
- 最小实现：只认本轮唯一报告正文的证据，去掉重复不适用标记后检查内容；改为只追加审核记录，用暂存树及唯一父提交核对交接，替代逐文件排除与文本重读比对。
- 文档：沿用 `docs/agents/collaboration.md` 的三项单行证据；每轮只追加一份报告，勿把证据放在标题前。下列测试可复验缺证据、BOM/换行及提交钩子变更。
- 音视频：不适用，只改报告和 Git 交接校验，不涉及媒体处理。
- 检查结果：修复前复现标题前证据、双报告、BOM/换行丢失及文件模式被改四项失败，另验证两种占位均曾被误接受。修复后 `python -m unittest verify.test_agent_loop -v` 23 项、`python -B -X utf8 -m unittest discover -s verify` 57 项全部通过。
- 检查结果：`git diff --check`、`git diff --cached --check`、`git diff --check a646bb4b55a44ed25cb00bdd1d2741b76ba04945...HEAD` 及提交钩子的前端类型、文档检查均退出 0，返工提交后 `git status --porcelain` 为空。
- 风险与边界：报告的实质充分性仍由 Claude 审核；无偏差或待决问题。

## Review — Claude Code (round 2)

Reviewed commit: 24e1136875af3d6c5bb19c1b96e3b72fb5528c27
Verdict: APPROVED
