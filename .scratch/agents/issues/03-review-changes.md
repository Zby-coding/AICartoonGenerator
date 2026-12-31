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

## Implementation Report

- 分支：`codex/agent/03-review-changes`，开工时固定 `integration/agent-workflow` 基线 `74c811a13ff93f95670ad55932def1a602c079ca`，实现提交 `97fa3dd7a9284e4ea2a9ad02948cb7bb96c855c9`。
- 变更文件：`scripts/agent_loop/review.py`、`verify/test_agent_review.py`，本卡单独提交报告和用法。
- 最小实现：沿用 PowerShell 中英文证据规则、阻塞段和末行标记。用标准库解析传入文本，按有效决定重放核销与轮次，恢复时复核记录与正文的一致性。
- 文档：本卡下方记录调度端调用顺序、协议和复验命令。可执行示例见 [REVIEW_INSTRUCTIONS](../../../scripts/agent_loop/review.py) 和 [专项测试](../../../verify/test_agent_review.py)。
- 音视频：不适用。仅校验文本与审查轮次，未涉及生成、配音、合成或导出，无媒体耗时、画质、音质、字幕及同步变化可测。

### 调度端用法

1. 从 `scripts.agent_loop.review` 导入接口。向 `verify_report(previous, current)` 传入追加前后两份完整任务卡文本。返回 `None` 后，由控制器独立核对提交并执行卡头检查。
2. 把 `REVIEW_INSTRUCTIONS`、固定基线、已审提交、任务卡及历轮问题交给只读审查端。首轮使用独立完整差异，返工对照增量，最终批准使用独立完整复审。首轮可省略 `Scope`，返工后批准必须明确 `Scope: FULL`。
3. 只将审查正文传给 `decision = parse_review(text)`。阻塞段每行按竖线分隔编号、严重程度、证据、依据、影响和责任人。段外用 `Verified: R001 | abc1234 | PASS | 复验命令和结果` 核销。部分进展用 `PARTIAL`，未解决用 `FAIL`，两者都保留阻塞项。
4. 用 `advance(history, decision, max_rounds=10)` 得到 `approved`、`rework` 或 `escalate`。先传既往决定，成功后再按序保存本次完整字典，含 `text`、`verified` 和 `scope`。仅把 `blocking` 交给返工端。审查格式或核销冲突抛出 `ValueError`，保留原文走技术重试。第 3、5、7、9 轮需本轮核销或复验证实仍在处理的问题有进展才能延期。上限取 1 至 10，同一编号连续两次返工仍存在则升级。

### 检查记录

- macOS Python 3.12.15 执行 `python3.12 -B -m unittest verify.test_agent_review`，首次因缺少 `scripts.agent_loop` 退出 1，逐项先复现后实现，最终 22 项通过、0 跳过、退出 0。
- `python3.12 -B -m unittest verify.test_agent_loop` 退出 0，23 项 Windows PowerShell 专属用例全部跳过。用 Python 在内存中比对 26 份 P2.4 历史报告与原脚本必填字段规则，4 份字段齐全，22 份缺项，判定一致。
- 两个 Python 文件均通过 `ast.parse(feature_version=(3, 10))` 语法检查。`git diff --check`、`git diff --cached --check` 和实现提交的 `git diff --check HEAD^ HEAD` 均无输出、退出 0。
- 偏差与风险：本机用 `python3.12` 执行卡头命令。复验记录的格式和编号由本模块核对，提交归属、复验内容真实性及独立上下文由控制器和审查端核实。WorkBuddy 登录不可用，独立审阅交上层在集成分支执行。无待决问题。
