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

## Implementation Report

- Branch: codex/agent/09-verify-workflow
- Commit: d8384787bba64315714b21aa68b34481c3ac0c6a
- 返工基线：本任务树快进至 `integration/agent-workflow` 的 `d541792ae1d1e2e883da9c2245c71b1db0621a98`。按本地 Standards / Spec 两轴发现修复 V1.0，未修改此前的卡头、验收、报告或五个分流标签。
- Changed files: `scripts/agent.py`、`scripts/agent_loop/{tickets,workflow,commands,delivery,publication,state,reporting}.py`、`verify/test_agent_workflow.py`、`verify/test_agent_acceptance.py`、`docs/agents/collaboration.md`。
- 授权与预检：共用去 BOM 的卡头解析，首行拒绝发布仍生效。项目默认、角色和卡片显式指定的模型都需本机授权；发布预检和追加授权检查发布模型及 `gh`。新卡显式写 Module / Action，已有业务动作文件名沿用 slug，不追改旧卡。
- 报告证据：新报告和补报告必须绑定本轮实现的完整 40 位 SHA，且该实现是报告唯一父提交。核对 Git 树和原卡字节，拒绝短 SHA、错误轮次、夹带代码或改写原文；保留中文字段及历史审查兼容。
- 资源：统一相对路径、分隔符和大小写；实现与独立检查互斥占用声明的固定端口和共享目录，编码不长持 GPU。提示 Codex 不得自行运行需要额外资源的检查。
- 交付核验：恢复整批时重新查询已完成项的实际远端与 CI，失败不解锁下游；处理清理中断和其他批次接续后的再核验。单卡过滤不丢失同主线未决 CI；持续查不到结果也暂停其他发布，JSON 和 Markdown 列出原因。模拟转成功后连续恢复两次，无重复实现、推送或清理。
- 历史修复：仅在明确授权、原卡允许且主线、交接及分支可核实时修复。建树前记录意图，原分支缺失可由已证实的交接重建；占用或证据不符交 Claude。假发布程序首次 reopen 在快进前失败、建树后预算暂停均已复验，重试核对本批次记录的仓库、分支、HEAD 及清洁状态后复用，不重新抢树。
- 调度与计量：retry 不唤醒暂停或停止的批次，也不发布无关获批卡；只处理可重试阶段及修复新解锁的下游。清理累计耗尽转人工，保留交付完成。控制器在假模型输出后中断时，从已退出调用的 stdout 恢复 8 输入和 2 输出 Token，10 Token 上限阻止新调用；重复恢复不重复记账，缺失费用仍未知。
- Checks run: macOS Python 3.10.22 `python3.10 -B -X utf8 -m unittest discover -s verify -p "test_agent*.py"` 共 187 项，164 通过（含本卡 12 项验收），23 项 Windows PowerShell 专属回归跳过，0 失败、0 错误。手册 7 个相对链接、示例卡与配置、五标签及命令入口核对通过；`git diff --check`、`git diff --cached --check` 和相对集成基线的差异检查通过。
- Minimality: 沿用临时 Git、裸库和假 CLI 夹具、原有 SQLite 领取和调用去重机制；复用追加树检查、CI 状态映射和用量解析，分离纯 Markdown 格式化。仅增加同主线待核验证据和针对性回归，不改备份或媒体实现，不增加依赖。
- Documentation: 见[协作手册](../../../docs/agents/collaboration.md)。先 `agent check CARD --publish`，获授权再 `agent run CARD --publish`。用 `agent status BATCH` 查看 `mainline_pending` 和失败原因；`agent resume BATCH` 复查，确认失败后用 `agent retry BATCH` 修复。预算暂停仅用 `agent resume BATCH --config FILE` 显式上调已触发的限额，不重载命令或授权。
- Media: 本轮只改控制器、说明和离线回归，不涉及生成、配音、合成或导出；互斥测试不代表真实 GPU 耗时、画质、声音或音画同步测量。
- Risks: 仅使用隔离本地仓库、假 CLI 和模拟 CI，未实跑 Windows、真实模型审批、远端发布或托管 CI。另一 Python 版本、全仓回归、正式审阅与集成由上层处理。

## Implementation Report

- Branch: codex/agent/09-verify-workflow
- Commit: fa33d3426d2374188dddd79a540c7d358025e336
- 复审基线：本任务分支快进至 `81c6b91ad79ef05f94733d8c23342038357d65a1`。只处理两轴复审的七项问题，保留原卡内容和前两轮报告。
- Changed files: `scripts/agent.py`、`scripts/agent_loop/{delivery,publication,state,tickets,workflow}.py`、`verify/test_agent_{acceptance,delivery,workflow}.py`、`docs/agents/collaboration.md`。
- 最新交付：复现旧合并转绿而同卡新合并失败仍领取下游。恢复先核对当前主线及远端的最新卡片变更，改用已验证的新交接与 CI，不继承旧发布授权。原卡已变但交接无法验证时保持等待。
- 跨目录：空状态下先只读查找最近可验证的主线交付，复验普通卡到 P8.9 版本卡及反向场景。未决 CI 阻止新发布；无审批的普通提交不会被当成交付，不向未选择的卡扩权。
- 多卡修复：复现两张失败卡相互阻塞及独立批次使用过期失败证据。先重查 CI，再按编号串行领取获授权的修复，其他卡保留可复查阶段。同主线跨批次保持互斥，缺失、进行中、取消或查询异常的必要检查均不视作确认失败。已测暂停修复后 CI 重跑及无关发布等待。
- 预算恢复：复现 01 输出 10 Token 后中断、高优先级 02 先调用。调度前核对全批次已安全退出的调用，按调用 ID 去重补账；达到 10 Token 限额时 02 无新调用，已完成检查保留，不抢占活进程。
- 清理上限：复现第一次清理未删引用且后验 CI 变为待定，转绿后累计清理三次。现在每次新调用登记一次 `cleanup_attempts`，不随 CI 轮询清零；`technicalRetries=1` 时最多两次，中断恢复不重复计次。
- 模型授权：本机命令前缀禁止直接用 `--model`、`--model=…`、`-m`、`-c model=…` 等覆盖模型。保留正常包装器，已保存的命令在接续前也校验。
- 报告格式：拒绝合写在一行的分支与实现 SHA 以及字段尾随说明，接受独立中文字段，历史审查格式不变。
- Checks run: macOS Python 3.10.22 `python3.10 -B -X utf8 -m unittest verify.test_agent_acceptance verify.test_agent_workflow verify.test_agent_delivery verify.test_agent_state verify.test_agent_tickets verify.test_agent_review` 共 142 项全部通过（含 12 项本卡验收），0 跳过。手册 7 个相对链接、示例配置与卡片、命令和五标签核对通过；`git diff --check`、`git diff --cached --check` 与基线差异检查通过。
- Minimality: 复用已有任务卡读取、Git 交接核验、SQLite 事务及调用去重、临时 Git 和假 CLI 夹具；只补交付证据核对、授权与调度边界，不增加依赖或修改业务模块。
- Documentation: 见[协作手册](../../../docs/agents/collaboration.md)。经授权用 `agent check CARD --publish` 预检和 `agent run CARD --publish` 启动，`agent status BATCH` 查看待核验记录，`agent resume BATCH` 复核现场，确认失败后 `agent retry BATCH` 串行修复。模型使用授权配置，不写入命令前缀。
- Media: 不涉及视频生成、配音、合成或导出，不适用耗时、质量和音画同步测量。
- Risks: 仅使用临时仓库、本地裸库、假 CLI 和模拟 CI。未实跑 Windows、真实模型、远端发布、托管 CI 或 GPU；整套 Agent 与全仓回归及正式审批由上层处理。

## Implementation Report

- Branch: codex/agent/09-verify-workflow
- Commit: 9fe0c6ac109e94207795de7e63c0fdb3871a42da
- 第四轮基线：本任务分支快进至本地 `integration/agent-workflow` 的 `f5c6047eaa8bdbc7f8027d760311064ba9da96ed`。按本地 Spec 与 Standards 复审去重后的七项问题先复现再修复，保留原卡及前三轮报告。
- Changed files: `scripts/agent.py`、`scripts/agent_loop/{delivery,publication,review,workflow}.py`、`verify/test_agent_{acceptance,workflow}.py`、`docs/agents/collaboration.md`。
- 补证与交付：复现普通卡追加补证后，空状态预检另一版本卡漏查原合并。逐笔验证单父、仅原卡、原文不变且只追加一份无裁决的报告；沿用原交接和实际合并 SHA 查询 CI。待定时不发布，成功后接续；普通提交不替代交付，篡改原文后补证仍阻塞。
- 重新授权：复现旧批次发现同卡新交付失败后无法修复。新交付不沿用旧授权或旧树归属；显式授权时核对路径、分支、原文、卡头许可、已审提交、交接及合并提交，为该卡固定新版本。复验新旧两个状态目录先后在同一分支完成修复，重复恢复无重复发布。
- 排队修复：复现 01 修复时 02 已转绿仍重开。现在拿到发布权后、建树前复查该卡精确 CI。转绿沿用原交付；另用临时夹具复验此时转待定也不建树，转绿后不重开或发布 02。
- 依赖：复现 01 依赖 02 且均失败时先重开 01 导致停滞。按已完成依赖筛选后再按编号串行修复，实测先 02 后 01，重复 retry 无额外动作。
- 中断隔离：复现日志 SHA 与意图不符使整批恢复退出。已退出命令的冲突只将该卡转人工，保留检查点、意图、日志及既有发布限制；独立 02 正常交付，连续恢复两次一致。活跃或无法核实的原执行者不被接管。
- 旧清理检查点：按同一合并 SHA 的清理意图和日志去重恢复旧计数，不计其他交付。复现旧记录已失败一次、第二次后验 CI 待定再转绿仍调用第三次；修正后 `technicalRetries=1` 含首次只调用两次，耗尽转人工。
- 临时 Git 故障：在清理中断及补证后分别模拟 `git log` 和 `git show` 超时。证据未明时保留原授权、清理进度和意图，暂停发布；恢复查询并核实同一交付后完成核对，清理未重复。
- Checks run: macOS Python 3.10.22 `python3.10 -B -X utf8 -m unittest verify.test_agent_acceptance verify.test_agent_workflow verify.test_agent_delivery verify.test_agent_review` 共 124 项全部通过，0 失败、0 错误、0 跳过。手册 7 个相对链接、示例卡及配置、检查入口、命令和五标签校验通过；`git diff --check`、`git diff --cached --check` 和相对基线的差异检查通过。
- Minimality: 复用原卡追加与审查结构校验、Git 交接证据、CI 核验、依赖表达式、既有意图和临时 Git 夹具，不新增依赖、命令或数据库表，不修改业务逻辑。
- Documentation: 见[协作手册](../../../docs/agents/collaboration.md)。用 `agent status BATCH` 检查阶段及待核验证据，恢复访问后 `agent resume BATCH`。原单卡批次发现新交付失败时，获授权后执行 `agent run CARD --publish` 重新固定该卡，再用 `agent retry BATCH` 修复仍失败且依赖满足的卡。
- Media: 本轮只改任务控制器、文档和离线测试，不涉及视频生成、配音、合成或导出，速度、质量及音画同步测量不适用。
- Risks: 仅使用临时仓库、本地裸库、假 CLI 和模拟 CI；未实跑 Windows、真实模型审批、外部远端、托管 CI 或 GPU。完整回归、正式审查、集成和推送由上层处理。

## Implementation Report

- Branch: codex/agent/09-verify-workflow
- Commit: 8e4cb5f4ca182bb225608aafa7e0bf464beab610
- 第五轮基线：`885cd536e4164b65c5dc07d2c6e7eed3fc9ca259`。按 Spec 复审发现，修复原卡批准后追加补证、原交付 CI 失败时无法重开的问题。
- Changed files: `scripts/agent_loop/delivery.py`、`scripts/agent_loop/publication.py`、`verify/test_agent_workflow.py`、`docs/agents/collaboration.md`。
- 复现与修复：原批次和丢失本地状态后重新授权的批次都曾因补证改变原卡而被 `git diff --exit-code` 阻断。现在重开前从当前主线读取原卡，验证补证历史及原已审提交、交接提交和合并提交。两个场景均从保留补证的最新主线修复，并关联原交付。
- Checks run: macOS Python 3.10.22 `python -B -X utf8 -m unittest verify.test_agent_acceptance` 13 项通过。新增两项先失败，修复后与原卡篡改、原分支重开两项定向回归共 4 项通过。另用隔离仓库验证两次补证间有其他提交仍只重开一次，改写原卡和补证夹带文件均未重开或再次发布。`npm run check:docs` 核对 7 份文档和 19 个脚本，`git diff --check` 和暂存检查通过。
- Minimality: 重开和交付复查共用主线证据读取，复用现有补证校验、三项提交比对与临时仓库夹具，无新增依赖或状态字段。
- Documentation: [协作手册](../../../docs/agents/collaboration.md)说明合法补证后用 `agent retry BATCH` 修复原交付的 CI 失败，保留补证并重新审查。
- Media: 仅涉及交付证据核验和测试，不涉及音视频生成、合成或导出，速度、质量和同步测量不适用。
- Risks: 使用本地裸库、假 CLI 和模拟 CI。未实测 Windows、真实模型、托管 CI 或 GPU，正式审批仍交 Claude Code。

## Implementation Report

- Branch: codex/agent/09-verify-workflow
- Commit: d4cbb6261c78d87d0e3c6afa811ebcc982d47656
- 第六轮基线：`6996988b41a122208674c1968fed64094540c2e4`。仅处理 Standards 复审的补证换行和重开前 Git 历史查询超时。
- Changed files: `scripts/agent_loop/delivery.py`、`scripts/agent_loop/publication.py`、`verify/test_agent_acceptance.py`、`verify/test_agent_delivery.py`、`docs/agents/collaboration.md`。
- 复现与修复：历史批次领取修复后查询交付超时，曾直接进入人工处理。现保留授权和发布限制，恢复访问后可重新核验并修复。连续补证若将标题拼到上一行，曾被视作合法；现在检查原卡和追加内容的换行边界。
- Checks run: macOS Python 3.10.22 新增两项均先失败，修复后与上轮两项共 4 项通过。`python -B -X utf8 -m unittest verify.test_agent_acceptance` 14 项全部通过，`npm run check:docs` 通过 7 份文档和 19 个脚本，工作树及暂存差异检查通过。
- 隔离复验：重开快进后中断，再模拟查询超时，保留原意图并接续，重复恢复仍只调用一次重开。首份补证末尾无换行，第二份以 LF 或 CRLF 起行均能修复，直接拼接标题则不重开、不再次发布。
- Minimality: 在现有追加校验处检查换行，在重开核对处复用轮询和已存意图。未改审批规则、状态结构或依赖。
- Documentation: [协作手册](../../../docs/agents/collaboration.md)说明补证标题另起一行，查询超时恢复后先执行 `agent resume BATCH`，确认失败再执行 `agent retry BATCH`。
- Media: 仅涉及 Git 交付证据及批次恢复，不改变音视频生成、合成或导出，速度、质量和同步测量不适用。
- Risks: 仅用本地临时仓库、假 CLI 与模拟 CI 验证。未实测 Windows、托管 CI、真实模型或 GPU，正式审批仍交 Claude Code。

## Implementation Report

- Branch: codex/agent/09-verify-workflow
- Commit: 9d768c95fe0de5cd0fb15eddef434a35f3ec04b1
- 第七轮基线：`256b658fc2622245726acbc790e398027069ed11`。按双轴复核共同发现修复重开中断后连续 Git 查询超时丢失操作记录的问题。
- Changed files: `scripts/agent_loop/publication.py`、`scripts/agent_loop/workflow.py`、`verify/test_agent_acceptance.py`、`verify/test_agent_workflow.py`、`docs/agents/collaboration.md`。
- 复现与修复：任务分支快进后中断，获锁核验超时再遇恢复预检超时，原先会从 repair 退回 ci。现在保留原阶段、意图、失败 CI 及发布限制，交付发生变化仍走原有核验逻辑。
- Checks run: macOS Python 3.10.22 新增中断回归先失败，修复后与上轮两项共 3 项通过。`python -B -X utf8 -m unittest verify.test_agent_acceptance` 15 项全部通过。另在合法补证后中断，通过 CLI 连续模拟 4 次查询超时，再恢复两次，原失败证据一致且只重开一次。`npm run check:docs` 核对 7 份文档和 19 个脚本，工作树及暂存差异检查通过。
- Minimality: 预检与获锁核验共用等待处理，复用已有中断夹具、轮询时间和操作意图，无新增存储或依赖。
- Documentation: [协作手册](../../../docs/agents/collaboration.md)说明中断修复连续查询失败时保留的证据，恢复访问后用 `agent resume BATCH` 接续。
- Media: 仅修改恢复流程与离线验收，不涉及音视频生成、合成或导出，速度、质量和同步测量不适用。
- Risks: 隔离仓库、假 CLI 与模拟 CI，未实测 Windows、托管 CI、真实模型或 GPU，正式审批仍交 Claude Code。

## Implementation Report

- Branch: codex/agent/09-verify-workflow
- Commit: 70f5ca009dac88913c208e57d16125945f696a78
- 第八轮基线：`d4ae7da3c213d39dc73e66e324e55acb3e87fe40`。按 Spec 复核修复重开命令发出前 Git 查询超时清空原失败 CI 的问题。
- Changed files: `scripts/agent_loop/publication.py`、`scripts/agent_loop/workflow.py`、`verify/test_agent_acceptance.py`、`docs/agents/collaboration.md`。
- Checks run: macOS Python 3.10.22 新增证据断言先失败，修复后 3 项定向回归和 `python -B -X utf8 -m unittest verify.test_agent_acceptance` 15 项均通过。另用隔离 CLI 连续模拟 4 次超时，status 与 result.json 均保留同一合并的失败检查，CI 转绿后未重开或再次发布。`npm run check:docs` 通过 7 份文档和 19 个脚本，工作树和暂存检查通过。
- Minimality: 复用历史等待处理和已存的 CI 记录。仅保留与合并提交匹配的失败证据，阶段仍限制发布，恢复时重新查询。
- Documentation: [协作手册](../../../docs/agents/collaboration.md)说明等待时保留的失败记录及 `agent resume BATCH` 复查要求。
- Media: 只涉及查询恢复和报告，无音视频生成、合成或导出，速度、质量和同步测量不适用。
- Risks: 使用临时仓库、假 CLI 和模拟 CI，未实测 Windows、托管 CI、真实模型或 GPU，正式审批仍交 Claude Code。
