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

## Implementation Report

- 分支 `codex/agent/04-lock-video`，开工基线 `12766eabd1f2b694b8d73340a27c6dc28406496b`，实现提交 `d48bc7dc0da43dcbfec552ab8f1f7294b0f9bbef`。
- 集成分支 `integration/agent-workflow` 的 `55ffecad25182f97d3d43b2190190683600a2dcb` 已合入任务分支，合并提交 `5b6b0e5b334c81ced402af2fae5b3d01b874a589`。
- 变更文件包括 `backend/manai/batch_lock.py`、`backend/manai/pipeline.py`、`verify/test_agent_video_lock.py` 及本卡。
- 最小实现：复用 `exclusive` 的系统文件锁和等待逻辑。视频进程只读打开同一个持久文件，关闭句柄或进程终止时由系统释放锁。按交接的直接入口范围，在 `pipeline.generate` 补上 Wan 视频提交至等待结束这一段的互斥。
- 文档：见本卡[用法与复验](#用法与复验)，含入口、机器共享路径和检查命令。
- 音视频：本轮验证进程互斥，ComfyUI 边界使用本地替身，未启动真实模型、配音或导出。生成、配音、导出耗时及画质、声音、字幕、音画同步均无实测数据。
- 风险与边界：本机实测 macOS arm64、Python 3.12.15，Windows 和跨系统账号访问权限待实机验证。独立 ComfyUI 在客户端异常退出后可能仍有在途任务，接管前按 Q20 核对服务队列。

### 用法与复验

进入视频推理前使用 `with video_worker(base):`。保留 `base` 调用参数，macOS 共用 `/tmp/manai-video-worker.lock`，Windows 共用 `%PROGRAMDATA%\ManAI\video-worker.lock`。每个验收目录仍用 `exclusive(path)`，同一路径重复领取即报占用。

- `rg video_worker backend/manai` 核对工作台 `local_video`、单镜 Wan `embedded_probe`、H3 `h3_probe` 以及 `run`、`redo` 共用的 `pipeline` 视频阶段。
- 测试结果：在仓库根目录执行 `python3.12 -B -m unittest verify.test_agent_video_lock`。首次跨工作树测试出现 `Two video workers entered together`，退出码 1。补测独立 ComfyUI 时同样复现提前提交，退出码 1。修复后及整合后各 5 项通过、0 跳过，退出码 0。
- 两个真实子进程分别加载临时工作树内的后端包，各用独立工作目录及 `TMPDIR`、`TEMP`、`TMP`。覆盖正常退出、强制终止后接管、Wan 提交前等待、等待服务期间持锁和验收目录隔离。
- `git diff --check`、`git diff --cached --check`、`git diff --check integration/agent-workflow HEAD` 和 `git merge-base --is-ancestor integration/agent-workflow HEAD` 均退出 0。

## Implementation Report · 第二轮

- 分支 `codex/agent/04-lock-video`，开工基线 `12766eabd1f2b694b8d73340a27c6dc28406496b`，本轮实现提交 `1a4206b545f3dcef1b2dcec83656f67aa1447a0c`。
- `git merge --no-edit integration/agent-workflow` 将 `ebd743f4273c166d1a9b861bc942f35d83f5124e` 合入任务分支，合并提交 `ed6ec760611512ead102a861fb829fcf216ae905`，退出 0。
- 变更文件：`backend/manai/batch_lock.py`、`backend/manai/pipeline.py`、`verify/test_agent_video_lock.py` 及本卡。
- 最小实现：复用机级锁和 ComfyUI 现有终态。仅外部视频提交前持锁写入并同步待核验记录，取得 `prompt_id` 后追加同步。确认完成、执行失败或取消才自动清除；结果不明时所有视频入口拒绝接管。直接推理不留标记，进程退出即释放系统锁。
- 文档：见本卡[外部视频任务核验与恢复](#外部视频任务核验与恢复)，含证据路径、恢复条件及复验命令。
- 音视频：只验证调度互斥与异常恢复，未改变生成参数或媒体处理。使用真实本机子进程和离线服务替身，未运行模型、配音或导出，故无生成、配音、导出耗时或画质、声音、字幕、同步实测结论。
- 风险与待决：按 Q20 补齐控制器退出后外部任务仍可能运行的保护，无其他范围变更。无法确认服务终态时须保持阻塞，不按时间或 PID 抢占。Windows 和跨系统账号访问权限未实机验证。

### 外部视频任务核验与恢复

1. 遇到 `Pending`，查看 macOS 的 `/tmp/manai-video-worker.pending` 或 Windows 的 `%PROGRAMDATA%\ManAI\video-worker.pending`。核对原进程 `pid`、服务 `port`、`client_id`、`workflow` 和已取得的 `prompt_id`。没有任务号不代表提交失败。
2. 核对对应 ComfyUI 的队列、历史记录，必要时查服务日志。只有确认原客户端已停止，且任务已经结束、已取消或从未受理，才可恢复。证据不足时保留标记，不要删除锁文件。
3. 在仓库根目录将下列命令中的占位值换为核实过的客户端 ID：`python -B -c "from backend.manai.batch_lock import clear_verified_video; clear_verified_video('核对过的client_id')"`。该操作不会取消任务；锁仍占用或 ID 不匹配时会拒绝清除，请重新核验。

- 测试结果：`python3.12 -B -m unittest verify.test_agent_video_lock` 先复现提交未知后直接入口误接管、超时缺少任务号及恢复证据不足。修复后和合入集成后在 macOS arm64、Python 3.12.15 均为 12 项通过、0 跳过，退出 0。用户另行确认 Python 3.10 的 12 项通过。
- 每组测试隔离机级路径；真实子进程分别验证直接进程被杀后可接管、服务客户端被杀后等待者仍被拦截。另测未知提交、超时禁止重投、恢复时的锁和身份检查、已确认终态、图片及验收目录隔离。
- `git diff --check`、`git diff --cached --check`、`git diff --check integration/agent-workflow HEAD`、`git merge-base --is-ancestor integration/agent-workflow HEAD` 均退出 0。

## Implementation Report · 第三轮

- 分支 `codex/agent/04-lock-video`，原开工基线 `12766eabd1f2b694b8d73340a27c6dc28406496b`。确认原树干净后，`git merge --no-edit integration/agent-workflow` 快进至本轮基线 `8321ace8b6c9c3fb0cf7f5b49d28e44411317822`，退出 0。本轮实现提交 `91ffb59c1cd4fb459f6e77cfa1f9474165f03de6`。
- 变更文件：`backend/manai/comfy.py`、`backend/manai/pipeline.py`、`verify/test_agent_video_lock.py` 及本卡。
- 勘误：第二轮报告中“用户另行确认 Python 3.10 的 12 项通过”实际是主控 Codex 用 macOS Python 3.10 另行验证，非最终用户实机验收。
- 最小实现：仅将 `POST /prompt` 的 HTTP 400 拒绝归为 `SubmissionRejected`，复用视频提交边界的终态清理逻辑。保留原错误详情，不触发生成失败自动重试，不捕获任意 `RuntimeError` 清除标记。
- 文档：见本卡[工作流拒绝与复验](#工作流拒绝与复验)，结果不明时仍按[外部视频任务核验与恢复](#外部视频任务核验与恢复)处理。
- 音视频：仅调整提交拒绝后的资源释放。使用隔离临时机级路径和离线 HTTP 替身，未调用外部服务、模型、配音或导出，无耗时、画质、声音、字幕及音画同步实测结论。
- 风险与待决：HTTP 5xx、响应传输失败、等待超时或缺少明确终态仍保留证据并阻止接管。未更改其他 HTTP 状态的处理；Windows 未实机复验。

### 工作流拒绝与复验

收到 `ComfyUI HTTP 400 /prompt` 时，本次视频提交未受理，程序自动移除本次 `.pending`，其他视频入口可立即接管。按错误详情修正工作流后再提交，无需手动解锁。旧版本遗留的标记仍须先核验。

- 测试结果：`python3.12 -B -m unittest verify.test_agent_video_lock.AgentVideoLockTests.test_rejected_prompt_releases_video_without_retry` 在修复前复现 `prompt_outputs_failed_validation` 后直接入口抛出 `Pending`，退出 1；修复后 1 项通过，退出 0。
- 本轮在 macOS arm64 直接运行 `/private/tmp/agent-flow-931e677-python/cpython-3.10-macos-aarch64-none/bin/python3.10 -B -X utf8 -m unittest verify.test_agent_video_lock`（3.10.22）和 `python3.12 -B -m unittest verify.test_agent_video_lock`（3.12.15），各 16 项通过、0 跳过，均退出 0。新增用例覆盖 HTTP 400 拒绝、503、提交响应断连及缺少明确执行失败事件的历史记录。
- `git diff --check`、`git diff --cached --check`、`git diff --check integration/agent-workflow HEAD`、`git merge-base --is-ancestor integration/agent-workflow HEAD` 均退出 0。
