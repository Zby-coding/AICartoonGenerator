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
